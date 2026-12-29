"use strict";

const screen = {
  ssmlEmphasis: (text) => `*${text}*`,
};

function heading(text) {
  return screen.ssmlEmphasis(text);
}

module.exports = { heading };
