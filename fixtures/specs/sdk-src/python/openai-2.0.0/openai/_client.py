from openai.resources.conversations import Conversations


class OpenAI:
    conversations: Conversations

    def __init__(self, api_key: str | None = None) -> None: ...
