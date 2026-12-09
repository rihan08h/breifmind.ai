import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from google import genai
from google.genai import types

from app.ai_interface import InterviewAnalysisDraft
from LLM.providers import GeminiProvider


class GeminiSchemaTests(unittest.TestCase):
    def test_interview_schema_on_wire_and_validated_response(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers['Content-Length']))
                requests.append(json.loads(body))
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(json.dumps({'candidates': [{
                    'content': {'role': 'model', 'parts': [{
                        'text': '{"target_requirement_resolved": true}'
                    }]},
                    'finishReason': 'STOP',
                }]}).encode())

            def log_message(self, *args):
                pass

        with HTTPServer(('127.0.0.1', 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                options = types.HttpOptions(base_url=f'http://127.0.0.1:{server.server_port}')
                with genai.Client(api_key='test-key', http_options=options) as client:
                    provider = GeminiProvider(api_key='test-key')
                    with patch.object(provider, '_client', return_value=client):
                        result = provider.generate_structured(
                            model='test-model', prompt='Invoice / Net terms',
                            response_model=InterviewAnalysisDraft,
                        )
            finally:
                server.shutdown()
                worker.join()
        self.assertEqual(len(requests), 1)
        config = requests[0]['generationConfig']
        self.assertNotIn('responseSchema', config)
        self.assertFalse(config['responseJsonSchema']['additionalProperties'])
        self.assertIn('next_question', config['responseJsonSchema']['properties'])
        self.assertTrue(result.parsed.target_requirement_resolved)
