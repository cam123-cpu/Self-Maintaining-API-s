"use strict";

const { twiml } = require("twilio");

/** Begrüßung für das Café ☕ */
function welcome(name) {
  const response = new twiml.VoiceResponse();
  const say = response.say("Grüezi");
  say.ssmlEmphasis({ level: "moderate" }, name);
  say.ssmlBreak({ time: "500ms" });
  return response.toString();
}

function orderCode(code) {
  const response = new twiml.VoiceResponse();
  response.say("Code:").ssmlSayAs({ "interpret-as": "characters" }, code);
  return response.toString();
}

module.exports = { welcome, orderCode };
