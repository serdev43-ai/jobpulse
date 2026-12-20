export interface SseMessage {
  event: string;
  data: string;
}

/**
 * Incremental Server-Sent Events parser: feed it decoded text chunks in any split, it calls
 * `onMessage` once per complete event block (spec: blocks end with a blank line; `data:` lines
 * are joined with "\n"; an optional single space after the colon is dropped).
 */
export function createSseParser(onMessage: (m: SseMessage) => void): (chunk: string) => void {
  let buffer = "";
  return (chunk: string) => {
    buffer = (buffer + chunk).replace(/\r\n?/g, "\n");
    let end: number;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith(":")) continue;
        const colon = line.indexOf(":");
        const field = colon < 0 ? line : line.slice(0, colon);
        const value = colon < 0 ? "" : line.slice(colon + 1).replace(/^ /, "");
        if (field === "event") event = value;
        else if (field === "data") data.push(value);
      }
      if (data.length > 0) onMessage({ event, data: data.join("\n") });
    }
  };
}
