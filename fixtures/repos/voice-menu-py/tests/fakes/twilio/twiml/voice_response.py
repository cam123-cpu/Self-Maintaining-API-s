"""A stand-in for the SDK with the old and the new method names."""


class Say:
    def __init__(self, message):
        self.parts = [message]

    def emphasis(self, words, level=None):
        self.parts.append(f'<emphasis level="{level}">{words}</emphasis>')

    def break_(self, strength=None, time=None):
        self.parts.append(f'<break time="{time}"/>')

    def say_as(self, words, interpret_as=None):
        self.parts.append(f'<say-as interpret-as="{interpret_as}">{words}</say-as>')

    ssml_emphasis, ssml_break, ssml_say_as = emphasis, break_, say_as


class VoiceResponse:
    def __init__(self):
        self.verbs = []

    def say(self, message, voice=None):
        self.verbs.append(Say(message))
        return self.verbs[-1]

    def __str__(self):
        return "".join(part for verb in self.verbs for part in verb.parts)
