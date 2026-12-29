// A stand-in for the SDK with the old and the new method names.
"use strict";

class Say {
  constructor(message) {
    this.parts = [message];
  }

  emphasis({ level }, words) {
    this.parts.push(`<emphasis level="${level}">${words}</emphasis>`);
  }

  break({ time }) {
    this.parts.push(`<break time="${time}"/>`);
  }

  sayAs(attributes, words) {
    this.parts.push(`<say-as interpret-as="${attributes["interpret-as"]}">${words}</say-as>`);
  }
}

Say.prototype.ssmlEmphasis = Say.prototype.emphasis;
Say.prototype.ssmlBreak = Say.prototype.break;
Say.prototype.ssmlSayAs = Say.prototype.sayAs;

class VoiceResponse {
  verbs = [];

  say(message) {
    this.verbs.push(new Say(message));
    return this.verbs.at(-1);
  }

  toString() {
    return this.verbs.flatMap((verb) => verb.parts).join("");
  }
}

module.exports = { twiml: { VoiceResponse } };
