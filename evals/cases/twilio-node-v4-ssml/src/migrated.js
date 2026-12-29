const twilio = require("twilio");

function greet(name) {
  const response = new twilio.twiml.VoiceResponse();
  const say = response.say("Hello");
  say.emphasis({ level: "strong" }, name);
  say.break({ time: "1s" });
  return response.toString();
}

module.exports = { greet };
