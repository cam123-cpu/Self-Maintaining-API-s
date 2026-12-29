const BOM = Buffer.from([0xef, 0xbb, 0xbf]);

/** Text of one file, with conversion between UTF-16 offsets and raw byte offsets. */
export class FileText {
  constructor(bytes) {
    this.bom = bytes.subarray(0, 3).equals(BOM) ? 3 : 0;
    // Throws for invalid UTF-8.
    this.text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes.subarray(this.bom));
    this.isAscii = this.text.length === bytes.length - this.bom;
  }

  #table() {
    if (this.table) return this.table;
    const table = new Uint32Array(this.text.length + 1);
    let byte = this.bom;
    for (let index = 0; index < this.text.length; index += 1) {
      table[index] = byte;
      const code = this.text.charCodeAt(index);
      if (code < 0x80) byte += 1;
      else if (code < 0x800) byte += 2;
      else if (code >= 0xd800 && code < 0xdc00) {
        // A pair is four bytes. Mark its middle, which is never a valid offset.
        table[index + 1] = 0xffffffff;
        index += 1;
        byte += 4;
      } else byte += 3;
    }
    table[this.text.length] = byte;
    this.table = table;
    return table;
  }

  toByte(offset) {
    if (this.isAscii) return offset + this.bom;
    const byte = this.#table()[offset];
    if (byte === undefined || byte === 0xffffffff) throw new Error("offset is not between two characters");
    return byte;
  }

  /** The offset of a byte position, or -1 if it is not the start of a character. */
  toOffset(byte) {
    if (this.isAscii) return byte - this.bom;
    return this.#table().indexOf(byte);
  }

  line(offset) {
    let count = 1;
    for (let at = this.text.indexOf("\n"); at !== -1 && at < offset; at = this.text.indexOf("\n", at + 1)) count += 1;
    return count;
  }
}
