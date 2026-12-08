import os
from http.cookies import SimpleCookie
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import jwt
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from starlette.requests import Request

from app import database
from app.auth_routes import (
    LoginRequest,
    RegisterRequest,
    UserProfile,
    get_optional_user,
    login_user,
    logout_user,
    refresh_tokens,
    register_user,
)
from app.security import _jwt_secret


def _request(*, origin=None):
    headers = []
    if origin:
        headers.append((b'origin', origin.encode('ascii')))
    return Request({
        'type': 'http',
        'method': 'POST',
        'path': '/api/auth',
        'query_string': b'',
        'headers': headers,
        'server': ('test', 443),
        'client': ('127.0.0.1', 12345),
        'scheme': 'https',
        'http_version': '1.1',
    })


class AuthSessionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.patches = patch.dict(
            os.environ,
            {
                'BRIEFMIND_DB_PATH': str(Path(self.tmp.name) / 'auth.sqlite'),
                'JWT_SECRET_KEY': 'unit-test-secret-that-is-never-used-in-production',
                'AUTH_REQUIRED': 'true',
                'ENVIRONMENT': 'development',
                'CORS_ORIGINS': 'http://localhost:5173',
            },
            clear=False,
        )
        self.patches.start()
        database.init_db()
        self.db = database.get_connection()

    def tearDown(self):
        self.db.close()
        self.patches.stop()
        self.tmp.cleanup()

    @staticmethod
    def _refresh_cookie(response):
        cookie = SimpleCookie()
        cookie.load(response.headers['set-cookie'])
        return cookie['briefmind_refresh'].value

    def test_registration_ignores_client_role_and_uses_httponly_refresh_cookie(self):
        payload = RegisterRequest.model_validate({
            'email': 'new-user@example.test',
            'name': 'New User',
            'password': 'correct-horse-battery',
            'role': 'admin',
        })
        response = Response()
        result = register_user(payload, _request(), response, self.db)

        self.assertEqual(result.user.role, 'pm')
        self.assertNotIn('refresh_token', result.model_dump())
        self.assertIn('httponly', response.headers['set-cookie'].lower())
        self.assertEqual(get_optional_user(
            authorization=f'Bearer {result.access_token}',
            db=self.db,
        ).id, result.user.id)

    def test_refresh_rotates_once_and_logout_revokes_access_and_refresh(self):
        registered = register_user(
            RegisterRequest(
                email='rotate@example.test',
                name='Rotate User',
                password='correct-horse-battery',
            ),
            _request(),
            Response(),
            self.db,
        )
        registration_response = Response()
        # A separate login establishes a cookie whose value is available to this client.
        login = login_user(
            LoginRequest(email='rotate@example.test', password='correct-horse-battery'),
            _request(),
            registration_response,
            self.db,
        )
        old_refresh = self._refresh_cookie(registration_response)
        rotated_response = Response()
        rotated = refresh_tokens(
            _request(origin='http://localhost:5173'),
            rotated_response,
            refresh_token=old_refresh,
            db=self.db,
        )
        new_refresh = self._refresh_cookie(rotated_response)
        self.assertNotEqual(old_refresh, new_refresh)

        with self.assertRaises(HTTPException) as replay:
            refresh_tokens(_request(), Response(), refresh_token=old_refresh, db=self.db)
        self.assertEqual(replay.exception.status_code, 401)

        profile = UserProfile(**login.user.model_dump())
        logout_user(
            Response(),
            user=profile,
            authorization=f'Bearer {rotated.access_token}',
            db=self.db,
        )
        with self.assertRaises(HTTPException):
            get_optional_user(
                authorization=f'Bearer {rotated.access_token}',
                db=self.db,
            )
        with self.assertRaises(HTTPException):
            refresh_tokens(_request(), Response(), refresh_token=new_refresh, db=self.db)
        self.assertTrue(registered.access_token)

    def test_production_auth_does_not_use_ephemeral_jwt_secret(self):
        with patch.dict(os.environ, {'AUTH_REQUIRED': 'true', 'JWT_SECRET_KEY': ''}):
            with self.assertRaisesRegex(RuntimeError, 'JWT_SECRET_KEY must be configured'):
                _jwt_secret()

    def test_project_routes_and_listing_are_scoped_to_the_authenticated_owner(self):
        from app.main import app

        with patch('app.main.AgentWorkspace'):
            with TestClient(app) as client:
                owner = client.post(
                    '/api/auth/register',
                    json={
                        'email': 'owner@example.test',
                        'name': 'Owner',
                        'password': 'correct-horse-battery',
                    },
                )
                outsider = client.post(
                    '/api/auth/register',
                    json={
                        'email': 'outsider@example.test',
                        'name': 'Outsider',
                        'password': 'correct-horse-battery',
                    },
                )
                owner_headers = {'Authorization': f"Bearer {owner.json()['access_token']}"}
                outsider_headers = {'Authorization': f"Bearer {outsider.json()['access_token']}"}
                project = client.post(
                    '/api/projects/empty',
                    json={'name': 'Private project'},
                    headers=owner_headers,
                )
                project_id = project.json()['id']

                self.assertEqual(project.status_code, 200)
                self.assertEqual(
                    client.get(f'/api/projects/{project_id}', headers=owner_headers).status_code,
                    200,
                )
                self.assertEqual(
                    client.get(f'/api/projects/{project_id}', headers=outsider_headers).status_code,
                    403,
                )
                self.assertEqual(
                    client.get('/api/projects', headers=outsider_headers).json(),
                    [],
                )
                self.assertEqual(
                    [item['id'] for item in client.get('/api/projects', headers=owner_headers).json()],
                    [project_id],
                )
                self.assertEqual(client.get('/api/tasks').status_code, 401)


if __name__ == '__main__':
    unittest.main()
