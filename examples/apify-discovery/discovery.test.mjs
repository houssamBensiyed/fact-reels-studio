import assert from "node:assert/strict";
import test from "node:test";
import { discover } from "./discovery.mjs";

test("YouTube searches the official API across license categories", async () => {
  const rows = await discover({ platform: "youtube", query: "reef camouflage", limit: 3 }, async (url, init) => {
    assert.equal(url.origin, "https://www.googleapis.com");
    assert.equal(url.pathname, "/youtube/v3/search");
    assert.equal(url.searchParams.get("q"), "reef camouflage");
    assert.equal(url.searchParams.has("videoLicense"), false);
    assert.equal(url.searchParams.get("maxResults"), "3");
    assert.equal(url.searchParams.has("key"), false);
    assert.equal(init.headers["X-Goog-Api-Key"], "test-key");
    assert.equal(init.redirect, "error");
    return Response.json({ items: [{ id: { videoId: "ABCdef12345" }, snippet: { title: "Reef close-up" } }] });
  }, { YOUTUBE_DATA_API_KEY: "test-key" });
  assert.deepEqual(rows, [{ post_url: "https://www.youtube.com/watch?v=ABCdef12345", title: "Reef close-up", description: "" }]);
});

test("TikTok filters the authorized creator's official feed", async () => {
  const rows = await discover({ platform: "tiktok", query: "reef", limit: 2 }, async (url, init) => {
    assert.equal(url.origin, "https://open.tiktokapis.com");
    assert.equal(url.pathname, "/v2/video/list/");
    assert.equal(init.headers.Authorization, "Bearer test-key");
    assert.deepEqual(JSON.parse(init.body), { max_count: 20 });
    return Response.json({ error: { code: "ok" }, data: { videos: [
      { title: "REEF", share_url: "https://www.tiktok.com/@creator/video/1" },
      { title: "REEF", share_url: "https://www.tiktok.com/@creator/video/2", is_aigc: true },
      { title: "Whale", share_url: "https://www.tiktok.com/@creator/video/3" },
    ] } });
  }, { TIKTOK_ACCESS_TOKEN: "test-key" });
  assert.deepEqual(rows.map(row => row.post_url), ["https://www.tiktok.com/@creator/video/1"]);
});

test("invalid input and missing platform secrets avoid requests", async () => {
  const noFetch = () => assert.fail("unexpected remote call");
  await assert.rejects(discover({ platform: "tiktok", query: "reef", limit: 0 }, noFetch, {}), /limit/);
  await assert.rejects(discover({ platform: "youtube", query: "reef", limit: 3 }, noFetch, {}), /YOUTUBE_DATA_API_KEY/);
});
