from twilio.twiml.voice_response import VoiceResponse


def greet(name):
    response = VoiceResponse()
    say = response.say("Hello")
    say.emphasis(name, level="strong")
    say.break_(time="1s")
    return str(response)
