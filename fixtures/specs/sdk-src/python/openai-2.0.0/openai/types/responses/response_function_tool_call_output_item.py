from typing import List, Union


class OutputContent:
    text: str


class ResponseFunctionToolCallOutputItem:
    id: str
    output: Union[str, List[OutputContent]]
