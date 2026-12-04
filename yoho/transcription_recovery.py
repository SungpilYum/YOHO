"""Output that cannot be safely made into a complete transcript."""


class WindowOutputError(RuntimeError):
    pass


class DecodedText(str):
    def __new__(cls, value, truncated=False):
        text = super().__new__(cls, value)
        text.truncated = truncated
        return text
