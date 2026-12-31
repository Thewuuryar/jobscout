"""LiteLLM chat client (the decision call lives in decide.py)."""
import os

import openai


def chat_client():
    return openai.OpenAI(
        base_url=os.environ["LITELLM_BASE_URL"], api_key=os.environ["LITELLM_API_KEY"]
    )
