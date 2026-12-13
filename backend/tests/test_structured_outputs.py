from dataclasses import replace
import os
from pathlib import Path
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pydantic import BaseModel

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / 'backend'
for root in (REPO_ROOT, BACKEND_ROOT):
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

from LLM.providers import (
    GeminiProvider,
    LLMResponse,
    ProviderError,
    StructuredOutputError,
)
from LLM.providers.openai_compat import OpenAICompatibleProvider
from LLM.registry import ModelRegistry, ModelSpec, ProviderSpec
from LLM.router import ModelRouter
from app import ai_interface
from app.main import _agent_inference_task, api_answer_question
from app.gemini_client import AIServiceError
from app.schemas import CodeAgentRequest, ProjectRecord, RequirementNode, SmartQuestion
from fastapi import HTTPException


class StructuredResponseTests(unittest.TestCase):
    def _router(self):
        registry = ModelRegistry()
        primary = ModelSpec(
            id='primary',
            provider='gemini',
            model_name='primary-model',
            capabilities=('discovery', 'clarification'),
        )
        fallback = ModelSpec(
            id='fallback',
            provider='nvidia',
            model_name='fallback-model',
            capabilities=('discovery', 'clarification'),
        )
        registry.providers = {
            'gemini': ProviderSpec(
                name='gemini',
                display_name='Gemini',
                protocol='gemini',
                api_key_env=('GEMINI_API_KEY',),
            ),
            'nvidia': ProviderSpec(
                name='nvidia',
                display_name='NVIDIA',
                protocol='openai_compatible',
                api_key_env=('NVIDIA_API_KEY',),
            ),
        }
        registry.models = [primary, fallback]
        router = ModelRouter(registry=registry, request_timeout_seconds=8)
        router.rank_candidates = Mock(return_value=[(primary, 1.0), (fallback, 0.5)])
        return router, primary, fallback

    def test_gemini_sdk_retries_are_disabled_for_router_managed_deadlines(self):
        provider = GeminiProvider(api_key='not-a-real-credential')
        with patch('google.genai.Client') as client:
            provider._client(timeout_seconds=4.5)

        options = client.call_args.kwargs['http_options']
        self.assertEqual(options.timeout, 4500)
        self.assertEqual(options.retry_options.attempts, 1)

    def test_parser_accepts_fenced_json_and_reports_only_path_and_type(self):
        parsed = OpenAICompatibleProvider.parse_structured_response(
            '```json\n{"target_requirement_resolved": false}\n```',
            ai_interface.InterviewAnalysisDraft,
        )
        self.assertFalse(parsed.target_requirement_resolved)

        with self.assertRaises(StructuredOutputError) as raised:
            OpenAICompatibleProvider.parse_structured_response(
                '{"target_requirement_resolved": null, "private": "do-not-show"}',
                ai_interface.InterviewAnalysisDraft,
            )
        error = raised.exception
        self.assertEqual(error.error_details[0]['path'], 'target_requirement_resolved')
        self.assertEqual(error.error_details[0]['type'], 'bool_type')
        self.assertNotIn('do-not-show', str(error))
        self.assertNotIn('private', str(error))

    def test_parser_reports_missing_nested_fields_and_invalid_enum(self):
        invalid = (
            '{"target_requirement_resolved": false, "new_requirements": ['
            '{"category":"Catalog","statement":"Search","status":"MAYBE",'
            '"depends_on":["wrong"]}]}'
        )
        with self.assertRaises(StructuredOutputError) as raised:
            OpenAICompatibleProvider.parse_structured_response(
                invalid,
                ai_interface.InterviewAnalysisDraft,
            )
        paths_and_types = {
            (item['path'], item['type']) for item in raised.exception.error_details
        }
        self.assertIn(('new_requirements.0.status', 'literal_error'), paths_and_types)
        self.assertIn(('new_requirements.0.depends_on.0', 'int_parsing'), paths_and_types)

    def test_parser_reports_missing_fields_and_conflict_question_nesting_errors(self):
        with self.assertRaises(StructuredOutputError) as missing:
            OpenAICompatibleProvider.parse_structured_response(
                '{}',
                ai_interface.InterviewAnalysisDraft,
            )
        self.assertIn(
            ('target_requirement_resolved', 'missing'),
            {
                (item['path'], item['type'])
                for item in missing.exception.error_details
            },
        )

        invalid = (
            '{"target_requirement_resolved":false,"conflicts":[{"existing_requirement_id":"r1",'
            '"new_requirement_index":"first","description":"Conflicts","resolution_options":null}],'
            '"next_question":{"category":"Security","prompt":"How?","options":[null]}}'
        )
        with self.assertRaises(StructuredOutputError) as raised:
            OpenAICompatibleProvider.parse_structured_response(
                invalid,
                ai_interface.InterviewAnalysisDraft,
            )
        paths_and_types = {
            (item['path'], item['type']) for item in raised.exception.error_details
        }
        self.assertIn(('conflicts.0.new_requirement_index', 'int_parsing'), paths_and_types)
        self.assertIn(('conflicts.0.resolution_options', 'list_type'), paths_and_types)
        self.assertIn(('next_question.options.0', 'string_type'), paths_and_types)

    def test_parser_rejects_unexpected_schema_fields(self):
        response = (
            '{"target_requirement_resolved":false,"user_approval":true}'
        )
        with self.assertRaises(StructuredOutputError) as raised:
            OpenAICompatibleProvider.parse_structured_response(
                response,
                ai_interface.InterviewAnalysisDraft,
            )
        self.assertIn(
            ('$', 'extra_forbidden'),
            {
                (item['path'], item['type'])
                for item in raised.exception.error_details
            },
        )

    def test_parser_rejects_ambiguous_duplicate_json_keys(self):
        with self.assertRaises(StructuredOutputError) as raised:
            OpenAICompatibleProvider.parse_structured_response(
                '{"target_requirement_resolved":false,'
                '"target_requirement_resolved":true}',
                ai_interface.InterviewAnalysisDraft,
            )
        self.assertEqual(raised.exception.error_details[0]['type'], 'json_invalid')

    def test_malformed_and_truncated_provider_responses_are_validation_failures(self):
        provider = OpenAICompatibleProvider(
            provider_name='test',
            api_key='not-a-real-credential',
            base_url='https://example.invalid/v1',
        )
        provider._client = Mock(return_value=SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=Mock(return_value=SimpleNamespace(
                        choices=[SimpleNamespace(
                            message=SimpleNamespace(content='{"value":"partial'),
                            finish_reason='length',
                        )],
                        usage=None,
                    ))
                )
            )
        ))

        class Draft(BaseModel):
            value: str

        with self.assertRaises(StructuredOutputError) as raised:
            provider.generate_structured(
                model='test-model',
                prompt='Generate a value.',
                response_model=Draft,
                max_output_tokens=32,
            )
        self.assertTrue(raised.exception.truncated)
        self.assertEqual(raised.exception.error_details[0]['type'], 'response_truncated')

        provider._client.return_value.chat.completions.create.return_value.choices[0].finish_reason = 'stop'
        with self.assertRaises(StructuredOutputError) as malformed:
            provider.generate_structured(
                model='test-model',
                prompt='Generate a value.',
                response_model=Draft,
                max_output_tokens=32,
            )
        self.assertEqual(malformed.exception.error_details[0]['type'], 'json_invalid')

    def test_openai_native_schema_mode_sends_a_strict_json_schema(self):
        class Draft(BaseModel):
            value: str

        completion = SimpleNamespace(
            choices=[SimpleNamespace(
                message=SimpleNamespace(content='{"value":"valid"}'),
                finish_reason='stop',
            )],
            usage=None,
        )
        create = Mock(return_value=completion)
        provider = OpenAICompatibleProvider(
            provider_name='test',
            api_key='not-a-real-credential',
            base_url='https://example.invalid/v1',
        )
        provider._client = Mock(return_value=SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        ))

        provider.generate_structured(
            model='test-model',
            prompt='Generate a value.',
            response_model=Draft,
            structured_mode='json_schema',
        )

        format_arg = create.call_args.kwargs['response_format']
        self.assertEqual(format_arg['type'], 'json_schema')
        self.assertTrue(format_arg['json_schema']['strict'])
        schema = format_arg['json_schema']['schema']
        self.assertEqual(schema['required'], ['value'])
        self.assertFalse(schema['additionalProperties'])

    def test_registry_includes_explicit_gemini_fallback_once(self):
        with patch.dict(os.environ, {'GEMINI_FALLBACK_MODELS': 'models/backup,backup,,'}):
            models = ModelRegistry().models
        self.assertEqual([m.id for m in models if m.model_name == 'backup'], ['gemini:backup'])

    def test_discovery_reserves_fallback_with_a_larger_primary_window(self):
        router, first, second = self._router()
        budgets = []

        def generate(*, model, timeout_seconds, **kwargs):
            budgets.append(timeout_seconds)
            if model == first.model_name:
                raise ProviderError('timeout', status_code=504, retryable=True)
            return LLMResponse(text='{"target_requirement_resolved":true}',
                               provider=second.provider, model=model, latency_ms=1)

        router.registry.build_provider = Mock(return_value=Mock(generate_structured=generate))
        with patch('LLM.router.time.monotonic', side_effect=lambda: sum(budgets)):
            router.generate_structured(prompt='test', response_model=ai_interface.InterviewAnalysisDraft,
                                       task='discovery', max_retries=0)
        self.assertAlmostEqual(budgets[0], 10.4)
        self.assertAlmostEqual(sum(budgets), 16)

    def test_clarification_reaches_third_endpoint_after_two_timeouts(self):
        router, first, second = self._router()
        alias = replace(first, id='alias')
        third = replace(first, id='third', model_name='another-model')
        router.rank_candidates.return_value = [(m, 1) for m in (first, alias, third, second)]
        elapsed = 0.0
        calls = []

        def generate(*, model, timeout_seconds, **kwargs):
            nonlocal elapsed
            calls.append(model)
            if model != third.model_name:
                elapsed += timeout_seconds
                raise ProviderError('timed out', status_code=504, retryable=True)
            self.assertGreater(timeout_seconds, 0)
            self.assertLessEqual(elapsed + timeout_seconds, 16.001)
            return LLMResponse(text='{"target_requirement_resolved":true}',
                               provider=third.provider, model=model, latency_ms=1)

        router.registry.build_provider = Mock(return_value=Mock(generate_structured=generate))
        with patch('LLM.router.time.monotonic', side_effect=lambda: elapsed):
            result = router.generate_structured(prompt='payment terms',
                                                response_model=ai_interface.InterviewAnalysisDraft,
                                                task='clarification', max_retries=0)
        self.assertEqual(calls, [first.model_name, second.model_name, third.model_name])
        self.assertTrue(result.parsed.target_requirement_resolved)

    def test_router_repairs_once_without_losing_original_prompt(self):
        router, primary, fallback = self._router()
        schema_error = StructuredOutputError(
            error_details=[{'path': 'target_requirement_resolved', 'type': 'missing'}],
            raw_output='{}',
        )
        repaired = ai_interface.InterviewAnalysisDraft(
            target_requirement_resolved=False,
            new_requirements=[],
            conflicts=[],
            next_question=None,
        )
        primary_provider = Mock()
        primary_provider.generate_structured.side_effect = [
            schema_error,
            LLMResponse(
                text='{}',
                provider='gemini',
                model=primary.model_name,
                latency_ms=3,
                parsed=repaired,
            ),
        ]
        router.registry.build_provider = Mock(return_value=primary_provider)
        original_prompt = 'Question: payment method\\nAnswer: not decided'

        response = router.generate_structured(
            prompt=original_prompt,
            response_model=ai_interface.InterviewAnalysisDraft,
            task='clarification',
            max_retries=0,
        )

        self.assertEqual(response.parsed, repaired)
        self.assertEqual(primary_provider.generate_structured.call_count, 2)
        repair_prompt = primary_provider.generate_structured.call_args.kwargs['prompt']
        self.assertIn(original_prompt, repair_prompt)
        self.assertIn('target_requirement_resolved (missing)', repair_prompt)
        self.assertEqual(
            router.status()['active_model'],
            f'gemini:{primary.model_name}',
        )

    def test_router_uses_separate_discovery_and_debugging_capabilities(self):
        registry = ModelRegistry()
        primary = ModelSpec(
            id='discovery-model',
            provider='gemini',
            model_name='discovery-model',
            capabilities=('discovery',),
        )
        repair_model = ModelSpec(
            id='repair-model',
            provider='nvidia',
            model_name='repair-model',
            capabilities=('repair',),
        )
        router = ModelRouter(registry=registry)
        router._configured_models = Mock(return_value=[primary, repair_model])

        discovery = router.rank_candidates(task='clarification')
        debugging = router.rank_candidates(task='debugging')

        self.assertEqual(discovery[0][0].id, primary.id)
        self.assertEqual(debugging[0][0].id, repair_model.id)

    def test_code_agent_request_routes_debugging_separately_from_coding(self):
        self.assertEqual(
            _agent_inference_task(CodeAgentRequest(message='Add a profile settings page.')),
            'coding',
        )
        self.assertEqual(
            _agent_inference_task(CodeAgentRequest(message='Debug the crash after sign-in.')),
            'debugging',
        )

    def test_router_falls_back_to_another_provider_after_failed_repair(self):
        router, primary, fallback = self._router()
        invalid = StructuredOutputError(
            error_details=[{'path': 'target_requirement_resolved', 'type': 'missing'}],
            raw_output='{}',
        )
        primary_provider = Mock()
        primary_provider.generate_structured.side_effect = [invalid, invalid]
        valid = ai_interface.InterviewAnalysisDraft(target_requirement_resolved=False)
        fallback_provider = Mock()
        fallback_provider.generate_structured.return_value = LLMResponse(
            text='{}',
            provider='nvidia',
            model=fallback.model_name,
            latency_ms=4,
            parsed=valid,
        )
        router.registry.build_provider = Mock(
            side_effect=lambda provider: (
                primary_provider if provider == primary.provider else fallback_provider
            )
        )

        response = router.generate_structured(
            prompt='Keep project context and answer history.',
            response_model=ai_interface.InterviewAnalysisDraft,
            task='clarification',
            max_retries=0,
        )

        self.assertEqual(response.parsed, valid)
        self.assertEqual(primary_provider.generate_structured.call_count, 2)
        fallback_provider.generate_structured.assert_called_once()
        self.assertEqual(
            router.status()['active_model'],
            f'nvidia:{fallback.model_name}',
        )

    def test_validation_and_fallback_outage_are_reported_without_model_input(self):
        router, primary, fallback = self._router()
        invalid = StructuredOutputError(
            error_details=[{'path': 'target_requirement_resolved', 'type': 'missing'}],
            raw_output='{"private-answer":"do-not-return"}',
        )
        primary_provider = Mock()
        primary_provider.generate_structured.side_effect = [invalid, invalid]
        fallback_provider = Mock()
        fallback_provider.generate_structured.side_effect = ProviderError(
            'request timed out',
            provider='nvidia',
            model=fallback.model_name,
            status_code=504,
            retryable=True,
        )
        router.registry.build_provider = Mock(
            side_effect=lambda provider: (
                primary_provider if provider == primary.provider else fallback_provider
            )
        )

        with self.assertRaises(StructuredOutputError) as raised:
            router.generate_structured(
                prompt='Original context remains internal.',
                response_model=ai_interface.InterviewAnalysisDraft,
                task='clarification',
                max_retries=0,
            )

        self.assertEqual(raised.exception.status_code, 504)
        self.assertIn('target_requirement_resolved (missing)', str(raised.exception))
        self.assertIn('HTTP 504', str(raised.exception))
        self.assertNotIn('do-not-return', str(raised.exception))

    def test_failed_answer_processing_does_not_change_or_save_project(self):
        requirement = RequirementNode(
            id='req-test',
            code='REQ-1',
            category='Payment',
            statement='Payment method is undecided.',
            status='MISSING',
            provenance='Unresolved Gap',
            is_blocker=True,
        )
        question = SmartQuestion(
            id='q-test',
            target_req_id=requirement.id,
            category='Payment',
            prompt='Which payment method should be supported?',
        )
        project = ProjectRecord(
            id='proj-test',
            title='Store',
            domain='Commerce',
            original_prompt='Build a store.',
            requirements=[requirement],
            questions=[question],
            created_at='2026-01-01T00:00:00+00:00',
            updated_at='2026-01-01T00:00:00+00:00',
        )
        database = Mock()
        with (
            patch('app.main.get_project', return_value=project),
            patch(
                'app.main.process_interview_answer',
                side_effect=AIServiceError(
                    'Structured response validation failed: target_requirement_resolved (missing).',
                    status_code=422,
                ),
            ),
            patch('app.main.save_project') as save_project,
        ):
            with self.assertRaises(HTTPException):
                api_answer_question(
                    project.id,
                    SimpleNamespace(question_id=question.id, answer='Bank transfer'),
                    db=database,
                )

        self.assertFalse(question.answered)
        self.assertIsNone(question.selected_option)
        self.assertEqual(project.turn_count, 1)
        save_project.assert_not_called()
        database.commit.assert_not_called()


if __name__ == '__main__':
    unittest.main()
