# TabCast

A static, browser-based Chrome tab broadcaster. It uses the browser's screen capture picker and sends audio/video directly to a Restream WHIP endpoint over WebRTC. No FFmpeg relay or stream-key storage is used.

## Run locally

Use any static HTTP server, then open the page in Chrome. For example:

```bash
python3 -m http.server 8000
```

Visit `http://localhost:8000`. Screen capture works in secure contexts such as localhost and HTTPS. This project has no build step or runtime dependencies.

## Go live

1. Open the target Restream event and select the **WHIP** tab.
2. Copy its **Stream URL** and paste it into TabCast's Restream WHIP URL field. Keep it private; it is an ingest credential even though it is not the RTMP stream key.
3. Click **Run stream**. If no source is selected yet, Chrome opens its screen/tab picker. Select the tab, optionally enable tab audio, and confirm sharing.
4. Confirm the incoming preview/status in Restream, then start/monitor the destination event as provided by Restream.
5. Click **Stop stream** in TabCast to end the session.

## Hosting

The static files can be hosted on any HTTPS static host, including a ChatGPT Site if it permits the JavaScript/WebRTC APIs and cross-origin WHIP requests. The Restream WHIP endpoint must allow the deployed origin via CORS. If the Site blocks screen capture or the WHIP request, host these same files on HTTPS at Netlify, Vercel, or Hostinger instead.

Restream's WHIP input is currently beta. The WHIP URL is entered only in page memory and is not saved to local storage or sent to a TabCast backend. Supported codec negotiation depends on Chrome and the current Restream endpoint.
