import { pathToFileURL } from "node:url";

const tiktokURL = "https://open.tiktokapis.com/v2/video/list/";
const youtubeURL = "https://www.googleapis.com/youtube/v3/search";

function bearer(token) {
  if (!token) throw new Error("A required platform token is missing");
  return { Authorization: "Bearer " + token };
}

async function jsonRequest(fetcher, url, options, service) {
  const response = await fetcher(url, {
    ...options,
    redirect: "error",
    signal: AbortSignal.timeout(12000),
  });
  if (!response.ok) throw new Error(service + " returned HTTP " + response.status);
  const reader = response.body.getReader();
  const chunks = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.length;
      if (size > 512 * 1024) throw new Error(service + " response is too large");
      chunks.push(value);
    }
  } finally {
    await reader.cancel();
  }
  return size ? JSON.parse(Buffer.concat(chunks).toString("utf8")) : null;
}

export async function discover(input, fetcher = fetch, env = process.env) {
  const { platform, limit } = input ?? {};
  const query = typeof input?.query === "string" ? input.query.trim() : "";
  if (!query || Buffer.byteLength(query) > 512 || !Number.isInteger(limit) || limit < 1 || limit > 10) {
    throw new Error("Pass query (1–512 bytes) and limit (1–10)");
  }
  if (platform === "youtube") {
    if (!env.YOUTUBE_DATA_API_KEY) throw new Error("Set YOUTUBE_DATA_API_KEY");
    const url = new URL(youtubeURL);
    url.search = new URLSearchParams({
      part: "snippet", type: "video", q: query,
      maxResults: String(limit), fields: "items(id/videoId,snippet(title,description))",
    });
    const result = await jsonRequest(fetcher, url, {
      headers: { "X-Goog-Api-Key": env.YOUTUBE_DATA_API_KEY },
    }, "YouTube Data API");
    return (result?.items ?? []).filter(({ id }) => /^[\w-]{11}$/.test(id?.videoId ?? ""))
      .slice(0, limit).map(({ id, snippet }) => ({
        post_url: "https://www.youtube.com/watch?v=" + id.videoId,
        title: snippet?.title ?? "", description: snippet?.description ?? "",
      }));
  }
  if (platform === "tiktok") {
    const url = new URL(tiktokURL);
    url.searchParams.set("fields", "id,title,video_description,share_url,is_aigc");
    const result = await jsonRequest(fetcher, url, {
      method: "POST",
      headers: { ...bearer(env.TIKTOK_ACCESS_TOKEN), "Content-Type": "application/json" },
      body: JSON.stringify({ max_count: 20 }),
    }, "TikTok Display API");
    if (result?.error?.code !== "ok" || !result.data) throw new Error("TikTok Display API did not return a video list");
    const needle = query.toLowerCase();
    return (result.data.videos ?? []).filter(video => video.is_aigc !== true && video.share_url &&
      [video.title, video.video_description].some(text => (text ?? "").toLowerCase().includes(needle)))
      .slice(0, limit).map(video => ({
        post_url: video.share_url, title: video.title ?? "", description: video.video_description ?? "",
      }));
  }
  throw new Error("Choose tiktok or youtube");
}

async function runActor(env) {
  const store = env.ACTOR_DEFAULT_KEY_VALUE_STORE_ID;
  const dataset = env.ACTOR_DEFAULT_DATASET_ID;
  const inputKey = env.ACTOR_INPUT_KEY ?? "INPUT";
  if (![store, dataset, inputKey].every(x => x && /^[\w-]{1,100}$/.test(x))) {
    throw new Error("Apify Actor runtime storage is missing");
  }
  const api = "https://api.apify.com/v2";
  const headers = bearer(env.APIFY_TOKEN);
  const input = await jsonRequest(fetch, api + "/key-value-stores/" + store + "/records/" + inputKey,
    { headers }, "Apify input");
  const items = await discover(input, fetch, env);
  if (items.length === 0) return;
  await jsonRequest(fetch, api + "/datasets/" + dataset + "/items", {
    method: "POST", headers: { ...headers, "Content-Type": "application/json" },
    body: JSON.stringify(items),
  }, "Apify dataset");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  runActor(process.env).catch(() => {
    console.error("Discovery failed. Check Actor input, platform secrets, scopes and quotas.");
    process.exitCode = 1;
  });
}
