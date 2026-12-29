from ivr.voice import Speaker


class Writer:
    def ssml_emphasis(self, text):
        return f"<emphasis>{text}</emphasis>"

    def write(self, text):
        return self.ssml_emphasis(text)


def ssml_break(seconds):
    return f"<break time='{seconds}s'/>"


def speak(text):
    speaker = Speaker()
    speaker.ssml_say_as(text)
    return ssml_break(1)


NAMES = ["ssml_prosody"]
