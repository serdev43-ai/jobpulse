import { createSseParser, type SseMessage } from "./sse";
import { citationLabel, fmtPct, fmtPp, fmtUsd, splitCitations } from "./format";
import { hashParams, pageFromHash } from "./route";

describe("createSseParser", () => {
  it("parses events split across arbitrary chunks", () => {
    const got: SseMessage[] = [];
    const feed = createSseParser((m) => got.push(m));
    const stream =
      'event: retrieval\ndata: {"retrieval":[]}\n\nevent: token\ndata: {"text":"SQL 60 "}\n\n: keep-alive\n\nevent: done\r\ndata: {"a":1}\r\n\r\n';
    for (let i = 0; i < stream.length; i += 7) feed(stream.slice(i, i + 7));
    expect(got).toEqual([
      { event: "retrieval", data: '{"retrieval":[]}' },
      { event: "token", data: '{"text":"SQL 60 "}' },
      { event: "done", data: '{"a":1}' },
    ]);
  });

  it("joins multi-line data and defaults the event name", () => {
    const got: SseMessage[] = [];
    createSseParser((m) => got.push(m))("data: a\ndata:b\n\n");
    expect(got).toEqual([{ event: "message", data: "a\nb" }]);
  });
});

describe("format", () => {
  it("formats money, shares and percentage points", () => {
    expect(fmtUsd(4000)).toBe("$4,000");
    expect(fmtPct(0.795)).toBe("80%");
    expect(fmtPct(null)).toBe("–");
    expect(fmtPp(2.34)).toBe("+2.3 pp");
    expect(fmtPp(-1)).toBe("−1.0 pp");
    expect(fmtPp(0)).toBe("±0.0 pp");
  });

  it("never claims full citation when sentences lack one", () => {
    expect(citationLabel({ grounded: true, uncited_sentences: 0 })).toBe("Every sentence cited");
    expect(citationLabel({ grounded: true, uncited_sentences: 1 })).toBe(
      "1 sentence without a citation",
    );
    expect(citationLabel({ grounded: true, uncited_sentences: 2 })).toBe(
      "2 sentences without a citation",
    );
    expect(citationLabel({ grounded: false })).toBe("Citations incomplete or invalid");
  });

  it("splits answers into text, vacancy citations and stats markers", () => {
    expect(splitCitations("SQL 60 [S1]. See [2] and [10].")).toEqual([
      { kind: "text", text: "SQL 60 " },
      { kind: "stat", label: "S1" },
      { kind: "text", text: ". See " },
      { kind: "cite", n: 2 },
      { kind: "text", text: " and " },
      { kind: "cite", n: 10 },
      { kind: "text", text: "." },
    ]);
  });
});

describe("pageFromHash", () => {
  it.each([
    ["", "trends"],
    ["#/search", "search"],
    ["#ask", "ask"],
    ["#/salaries?x=1", "salaries"],
    ["#/admin", "trends"],
  ])("%s → %s", (hash, page) => expect(pageFromHash(hash)).toBe(page));
});

describe("hashParams", () => {
  it("reads deep-link parameters", () => {
    expect(hashParams("#/search?q=dbt%20Snowflake").get("q")).toBe("dbt Snowflake");
    expect(hashParams("#/ask").get("q")).toBeNull();
  });
});
