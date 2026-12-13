export function isBareGreeting(text, { attachments, prompt, question, confirmation, build }) {
  return !attachments && !prompt && !question && !confirmation && !build &&
    /^(?:hi|hello|hey|namaste)[!.?]*$/i.test(text.trim());
}
