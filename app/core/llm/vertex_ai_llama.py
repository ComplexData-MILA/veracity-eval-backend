import asyncio
import base64
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import AsyncGenerator, List
from datetime import UTC, datetime
import openai
from google.oauth2 import service_account
from google.auth.transport import requests

from app.core.llm.interfaces import LLMProvider
from app.core.llm.messages import Message, Response, ResponseChunk

logger = logging.getLogger(__name__)

# The OpenAI client is synchronous, so its calls run on these threads instead of stalling the event loop for every
# request. Not AsyncOpenAI: its connections are tied to one event loop, and the eval harnesses reuse providers across loops.
_LLM_THREADS = ThreadPoolExecutor(max_workers=64, thread_name_prefix="llm")


async def _in_thread(fn, *args, **kwargs):
    return await asyncio.get_running_loop().run_in_executor(_LLM_THREADS, partial(fn, *args, **kwargs))


class VertexAILlamaProvider(LLMProvider):
    def __init__(self, settings, model_id: str | None = None, location: str | None = None):
        try:
            location = location or settings.VERTEX_AI_LOCATION
            creds_path = settings.GOOGLE_APPLICATION_CREDENTIALS
            logger.info(f"Loading service account from: {creds_path}")

            if not os.path.exists(creds_path):
                raise FileNotFoundError(f"Service account file not found at: {creds_path}")

            try:
                with open(creds_path, "r") as f:
                    creds_content = json.loads(f.read())
                    logger.info(f"Using service account: {creds_content.get('client_email')}")
                    logger.info(f"Project ID from creds: {creds_content.get('project_id')}")
                logger.info("Successfully loaded service account as JSON")
            except json.JSONDecodeError:
                logger.info("File is not JSON, attempting base64 decode")
                with open(creds_path, "r") as f:
                    base64_content = f.read()
                    try:
                        decoded_content = base64.b64decode(base64_content)
                        creds_content = json.loads(decoded_content)
                        logger.info(f"Using service account (after base64): {creds_content.get('client_email')}")
                        logger.info(f"Project ID from creds (after base64): {creds_content.get('project_id')}")
                        with open(creds_path, "w") as f:
                            json.dump(creds_content, f)

                        logger.info("Successfully decoded base64 content to JSON")
                    except Exception as e:
                        logger.error(f"Failed to decode base64 content: {str(e)}")
                        raise

            self.credentials = service_account.Credentials.from_service_account_file(
                creds_path, scopes=["https://www.googleapis.com/auth/cloud-platform"]
            )

            auth_req = requests.Request()
            self.credentials.refresh(auth_req)

            project_path = f"projects/{settings.GOOGLE_CLOUD_PROJECT}"
            location_path = f"locations/{location}"
            # The global endpoint has no region prefix on the host
            if location == "global":
                host = "aiplatform.googleapis.com"
            else:
                host = f"{location}-aiplatform.googleapis.com"
            base_url = f"https://{host}/v1/{project_path}/{location_path}/endpoints/openapi"

            logger.info(f"Initializing OpenAI client with base URL: {base_url}")

            self.client = openai.OpenAI(
                base_url=base_url,
                api_key=self.credentials.token,
                default_headers={"Authorization": f"Bearer {self.credentials.token}"},
                timeout=settings.LLM_TIMEOUT_SECONDS,
                max_retries=settings.LLM_MAX_RETRIES,
            )

            self.model_id = model_id or settings.LLAMA_MODEL_NAME
            self.max_output_tokens = settings.LLM_MAX_OUTPUT_TOKENS
            self.safety_settings = {
                "enabled": True,
                "llama_guard_settings": {},
            }
            # Llama Guard settings are Llama-only; other models reject the field with a 400
            self.extra_body = (
                {"extra_body": {"google": {"model_safety_settings": self.safety_settings}}}
                if "llama" in self.model_id
                else None
            )

            logger.info("Successfully initialized Vertex AI Llama provider")
            logger.info(f"Model: {self.model_id}")
            logger.info(f"Project: {settings.GOOGLE_CLOUD_PROJECT}")
            logger.info(f"Location: {location}")

        except Exception as e:
            logger.error(f"Failed to initialize Vertex AI Llama provider: {str(e)}", exc_info=True)
            raise

    def _refresh_token_if_needed(self):
        """Refresh the access token if needed"""
        if not self.credentials.valid:
            auth_req = requests.Request()
            self.credentials.refresh(auth_req)
            # A client copy with the new token: client.default_headers is a fresh dict on every read, so assigning
            # into it was lost and long-lived providers kept sending the expired token (401 after about an hour)
            token = self.credentials.token
            self.client = self.client.with_options(api_key=token, default_headers={"Authorization": f"Bearer {token}"})
            logger.info("Refreshed access token")

    async def generate_response(
        self, messages: List[Message], temperature: float = 0.7, json_mode: bool = False
    ) -> Response:
        try:
            self._refresh_token_if_needed()

            logger.debug(f"Generating response with temperature {temperature}")
            logger.debug(f"Number of messages: {len(messages)}")
            logger.debug(f"Model ID: {self.model_id}")

            # Vertex's safety filter intermittently blocks Llama 4 replies (finish_reason "content_filter",
            # content None) on sensitive but legitimate claims; a resample usually passes.
            for _ in range(3):
                response = await _in_thread(
                    self.client.chat.completions.create,
                    model=self.model_id,
                    messages=[{"role": m.role, "content": m.content} for m in messages],
                    temperature=temperature,
                    max_tokens=self.max_output_tokens,
                    extra_body=self.extra_body,
                    **({"response_format": {"type": "json_object"}} if json_mode else {}),
                )
                if response.choices[0].message.content is not None:
                    break
                logger.warning(f"Empty response (finish_reason={response.choices[0].finish_reason}), retrying")

            return Response(
                text=response.choices[0].message.content,
                confidence_score=response.choices[0].finish_reason != "content_filtered",
                created_at=datetime.now(UTC),
                metadata={"model": self.model_id, "finish_reason": response.choices[0].finish_reason},
            )

        except Exception as e:
            logger.error(f"Error generating response from {self.model_id}: {type(e).__name__} {e}", exc_info=True)
            if hasattr(e, "response"):
                logger.error(f"Response status: {e.response.status_code}")
                logger.error(f"Response text: {e.response.text}")
            raise

    async def generate_stream(
        self, messages: List[Message], temperature: float = 0.7
    ) -> AsyncGenerator[ResponseChunk, None]:
        """Generate a streaming response."""
        try:
            self._refresh_token_if_needed()

            logger.debug("Starting stream generation")
            logger.debug(f"Messages: {messages}")

            response = await _in_thread(
                self.client.chat.completions.create,
                model=self.model_id,
                messages=[{"role": m.role, "content": m.content} for m in messages],
                temperature=temperature,
                max_tokens=self.max_output_tokens,
                stream=True,
                extra_body=self.extra_body,
            )

            finish_reason = None
            chunks = iter(response)
            # Each read waits on the network, so it runs on a thread too
            while (chunk := await _in_thread(next, chunks, None)) is not None:
                if chunk.choices and chunk.choices[0].finish_reason:
                    finish_reason = chunk.choices[0].finish_reason
                if chunk.choices and chunk.choices[0].delta.content:
                    content = chunk.choices[0].delta.content
                    logger.debug(f"Streaming chunk: {content}")
                    yield ResponseChunk(text=content, is_complete=False, metadata={"model": self.model_id})
                    # Small delay for chunking
                    await asyncio.sleep(0.01)

            yield ResponseChunk(
                text="", is_complete=True, metadata={"model": self.model_id, "finish_reason": finish_reason}
            )

        except Exception as e:
            logger.error(f"Error in generate_stream: {str(e)}", exc_info=True)
            raise
