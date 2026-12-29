class PlainText:
    """Writes the menu for screens. It has its own SSML-like helpers."""

    def ssml_emphasis(self, text: str) -> str:
        return f"*{text}*"


def heading(text: str) -> str:
    return PlainText().ssml_emphasis(text)
