// Stand-in for tests, not the real package. Signatures follow the published twilio 4.0.0, read on 2026-12-28.
import VoiceResponse from "./lib/twiml/VoiceResponse";

declare function twilio(accountSid: string, authToken: string): unknown;

declare namespace twilio {
  namespace twiml {
    export { VoiceResponse };
  }
}

export = twilio;
