import assert from "node:assert/strict";
import { describe, it } from "node:test";
import { formatCitationLabel, resolveCitationUrl } from "../citations.ts";

describe("resolveCitationUrl", () => {
  it("upgrades http arXiv links to https", () => {
    assert.equal(
      resolveCitationUrl("http://arxiv.org/abs/2501.12345"),
      "https://arxiv.org/abs/2501.12345",
    );
  });

  it("strips surrounding brackets and preserves https/http URLs", () => {
    assert.equal(resolveCitationUrl("[https://example.com/doc]"), "https://example.com/doc");
    assert.equal(resolveCitationUrl("  http://example.com/x  "), "http://example.com/x");
  });

  it("resolves valid github shorthand and rejects invalid/traversal specs", () => {
    assert.equal(
      resolveCitationUrl("github:fastapi/fastapi"),
      "https://github.com/fastapi/fastapi",
    );
    assert.equal(resolveCitationUrl("github:owner/repo/extra"), null);
    assert.equal(resolveCitationUrl("github:../secret"), null);
    assert.equal(resolveCitationUrl("github:onlyowner"), null);
  });

  it("resolves wikipedia shorthand with encoded spaces", () => {
    assert.equal(
      resolveCitationUrl("wikipedia:FastAPI framework"),
      "https://en.wikipedia.org/wiki/FastAPI_framework",
    );
    assert.equal(resolveCitationUrl("wikipedia:   "), null);
  });

  it("resolves numeric Hacker News IDs and rejects non-numeric values", () => {
    assert.equal(
      resolveCitationUrl("hn:42012345"),
      "https://news.ycombinator.com/item?id=42012345",
    );
    assert.equal(resolveCitationUrl("hn:abc"), null);
    assert.equal(resolveCitationUrl("hn:123?x=1"), null);
  });

  it("rejects javascript: and unknown schemes", () => {
    assert.equal(resolveCitationUrl("javascript:alert(1)"), null);
    assert.equal(resolveCitationUrl("data:text/html,<h1>hi</h1>"), null);
    assert.equal(resolveCitationUrl("   "), null);
  });
});

describe("formatCitationLabel", () => {
  it("strips protocol prefixes and truncates long labels to 52 chars", () => {
    assert.equal(
      formatCitationLabel("https://github.com/anurag-jaiswal-aj/agent-replay"),
      "github.com/anurag-jaiswal-aj/agent-replay",
    );
    assert.equal(formatCitationLabel("http://example.com/path"), "example.com/path");
    const longLabel = formatCitationLabel(`https://example.com/${"a".repeat(80)}`);
    assert.equal(longLabel.length, 52);
  });
});
