export function resolveCitationUrl(raw: string): string | null {
  const c = raw.trim().replace(/^\[|\]$/g, "");
  if (c.startsWith("http://arxiv.org/")) return c.replace("http://", "https://");
  if (c.startsWith("http://") || c.startsWith("https://")) return c;
  if (c.startsWith("github:")) {
    const repo = c.slice("github:".length).trim();
    if (/^[A-Za-z0-9_.\-]+\/[A-Za-z0-9_.\-]+$/.test(repo)) {
      const [owner, name] = repo.split("/");
      if (owner !== "." && owner !== ".." && name !== "." && name !== "..") {
        return `https://github.com/${repo}`;
      }
    }
  }
  if (c.startsWith("wikipedia:")) {
    const title = c.slice("wikipedia:".length).trim().replace(/\s+/g, "_");
    if (title) {
      return `https://en.wikipedia.org/wiki/${encodeURIComponent(title)}`;
    }
  }
  if (c.startsWith("hn:")) {
    const id = c.slice("hn:".length).trim();
    if (/^\d+$/.test(id)) {
      return `https://news.ycombinator.com/item?id=${id}`;
    }
  }
  return null;
}

export function formatCitationLabel(raw: string): string {
  return raw.replace(/^https?:\/\//, "").slice(0, 52);
}
