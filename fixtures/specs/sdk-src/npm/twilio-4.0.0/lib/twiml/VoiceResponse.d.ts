declare class VoiceResponse {
  say(message: string): VoiceResponse.Say;
  say(attributes: Record<string, string>, message: string): VoiceResponse.Say;
  toString(): string;
}

declare namespace VoiceResponse {
  class Say {
    break(attributes?: { strength?: string; time?: string }): void;
    emphasis(words: string): void;
    emphasis(attributes: Record<string, string>, words: string): void;
    lang(words: string): void;
    lang(attributes: Record<string, string>, words: string): void;
    p(words: string): void;
    p(attributes: Record<string, string>, words: string): void;
    phoneme(words: string): void;
    phoneme(attributes: Record<string, string>, words: string): void;
    prosody(words: string): void;
    prosody(attributes: Record<string, string>, words: string): void;
    s(words: string): void;
    s(attributes: Record<string, string>, words: string): void;
    sayAs(words: string): void;
    sayAs(attributes: Record<string, string>, words: string): void;
    sub(words: string): void;
    sub(attributes: Record<string, string>, words: string): void;
    w(words: string): void;
    w(attributes: Record<string, string>, words: string): void;
  }
}

export = VoiceResponse;
