# Find footage with Apify

Use a matching local clip to inspect and render a TikTok or YouTube post. Keep the original post URL and creator name for your edit plan.

## Set up a search task

1. Deploy [examples/apify-discovery](../examples/apify-discovery) as a private Apify Actor and create a task from the build.
2. Add `YOUTUBE_DATA_API_KEY` to the Actor's secrets for YouTube search. For TikTok, add a creator-authorized `TIKTOK_ACCESS_TOKEN` with the `video.list` scope.
3. Set `APIFY_TOKEN` and `APIFY_DISCOVERY_TASK_ID` in your shell.

Search for the action you want on screen:

```sh
./studio apify-discover --platform youtube --query 'octopus blends into coral' --limit 8
./studio apify-discover --platform tiktok --query 'coral reef' --limit 8
```

YouTube search covers all license categories. The bundled TikTok integration checks one page of recent posts from the connected creator. Results contain post links and text. Bring the matching video file into your job folder to use it.

The CLI accepts another authorized Apify task with the same input and output. The task receives `platform`, `query`, and `limit` and returns rows with `post_url`, `title`, and `description`. The CLI uses a 45-second timeout, accepts up to 10 results, and sends a USD 0.10 charge cap with the request.
