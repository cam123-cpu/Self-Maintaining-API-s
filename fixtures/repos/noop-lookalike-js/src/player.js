const { Voice } = require("./voice");

function announce(text) {
  const voice = new Voice();
  voice.ssmlEmphasis(text);
  voice.ssmlBreak(1);
  return voice.lines;
}

module.exports = { announce };
