const twilio = require("twilio");

const { VoiceResponse } = twilio.twiml;

function greet(name) {
  const response = new VoiceResponse();
  const say = response.say("Hello");
  say.ssmlEmphasis({ level: "strong" }, name);
  say.ssmlBreak({ time: "1s" });
  return response.toString();
}

function readCode(code) {
  const response = new twilio.twiml.VoiceResponse();
  response.say("Your code is").ssmlSayAs({ "interpret-as": "digits" }, code);
  return response.toString();
}

function byName(text) {
  const say = new VoiceResponse().say("Hello");
  return say["ssmlLang"](text);
}

module.exports = { greet, readCode, byName };
