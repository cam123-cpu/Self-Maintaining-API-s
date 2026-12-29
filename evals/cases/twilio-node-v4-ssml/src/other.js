const { speaker } = require("./speaker");

class Writer {
  ssmlEmphasis(text) {
    return `<emphasis>${text}</emphasis>`;
  }

  write(text) {
    return this.ssmlEmphasis(text);
  }
}

function ssmlBreak(seconds) {
  return `<break time="${seconds}s"/>`;
}

function speak(text) {
  speaker.ssmlSayAs(text);
  return ssmlBreak(1);
}

const names = ["ssmlProsody"];

module.exports = { Writer, speak, names };
