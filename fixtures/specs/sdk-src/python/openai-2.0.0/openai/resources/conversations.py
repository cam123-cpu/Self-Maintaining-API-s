from openai.types.responses.response_function_tool_call_output_item import ResponseFunctionToolCallOutputItem


class Conversations:
    def last_tool_output(self, conversation_id: str) -> ResponseFunctionToolCallOutputItem: ...
