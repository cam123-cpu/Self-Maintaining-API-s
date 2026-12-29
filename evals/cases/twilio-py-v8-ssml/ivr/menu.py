from twilio.twiml.voice_response import Say, VoiceResponse


def greet(name):
    response = VoiceResponse()
    say = response.say("Hello")
    say.ssml_emphasis(name, level="strong")
    say.ssml_break(time="1s")
    return str(response)


def read_code(code):
    response = VoiceResponse()
    response.say("Your code is").ssml_say_as(code, interpret_as="digits")
    return str(response)


def slow(text):
    say = Say()
    say.ssml_prosody(text, rate="slow")
    return say


def by_name(say_tag, method):
    say = VoiceResponse().say(say_tag)
    return getattr(say, "ssml_lang")(method)
