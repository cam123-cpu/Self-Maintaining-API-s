/** Our own speech helper. It does not use Twilio. */
class Voice {
  constructor() {
    this.lines = [];
  }

  ssmlEmphasis(text) {
    this.lines.push(`<emphasis>${text}</emphasis>`);
  }

  ssmlBreak(seconds) {
    this.lines.push(`<break time="${seconds}s"/>`);
  }
}

module.exports = { Voice };
