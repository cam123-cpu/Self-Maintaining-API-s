from twilio.twiml.voice_response import VoiceResponse


def welcome(name: str) -> str:
    response = VoiceResponse()
    say = response.say("Grüß Gott,", voice="Polly.Vicki")
    say.ssml_emphasis(name, level="moderate")
    say.ssml_break(time="500ms")
    return str(response)


def order_code(code: str) -> str:
    response = VoiceResponse()
    line = response.say("Ihr Code: ☕")
    line.ssml_say_as(code, interpret_as="characters")
    return str(response)
