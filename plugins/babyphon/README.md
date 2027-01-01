# Baby monitor (Home Assistant)

A card on **Today** with a switch. It moves one helper or switch in Home Assistant; your automations there do the rest. While the baby monitor is on, the card shows the camera live across the full width.

## What it does, and what it does not

- **Switch:** turns `input_boolean.…` or `switch.…` on and off. Before it goes off, the app asks. The card only changes once Home Assistant really reports the new state.
- **Live picture:** motion JPEG, for example from [go2rtc](https://github.com/AlexxIT/go2rtc). *LIVE* stands on the picture only while new pictures arrive.
- **Who sees it:** only grown-ups (partner, admin). Children and guests get neither card nor picture.
- **No sound in the app, no notifications.** Leave both to Home Assistant: an app card is no replacement for an alarm.
- **For an app of your own:** `GET /api/plugins/babyphon/sound` passes the sound on (AAC) to signed-in grown-ups while the baby monitor is on.

## What you need

- A Familienhub newer than 1.1.1, connected to Home Assistant (*Administration → Plugins & access → Home Assistant*).
- A helper in Home Assistant (*Settings → Devices & services → Helpers → Toggle*) that starts your automations.
- A camera in Home Assistant, better with go2rtc.

## Settings

| Setting | Required | Meaning |
|---|---|---|
| `BABYPHON_SWITCH` | yes | the helper or switch, e.g. `input_boolean.babyphon` |
| `BABYPHON_STREAM_URL` | no | address of the live picture, as the **hub** reaches it, e.g. `http://go2rtc.local:1984/api/stream.mjpeg?src=baby` |
| `BABYPHON_SOUND_URL` | no | only for an app of your own: address of the sound (AAC), e.g. `http://go2rtc.local:1984/api/stream.aac?src=baby` |
| `BABYPHON_STREAM_USER`, `BABYPHON_STREAM_PASSWORD` | no | if these addresses ask for them (Basic auth) |
| `BABYPHON_CAMERA` | no | used without an address: the camera in Home Assistant, e.g. `camera.nursery`. Many cameras give only about one picture per second this way |

### go2rtc

Most cameras send H.264. go2rtc turns it into motion JPEG on demand:

```yaml
streams:
  baby: rtsp://user:password@camera/stream
  baby_mjpeg: ffmpeg:baby#video=mjpeg
```

Then use `…/api/stream.mjpeg?src=baby_mjpeg`. Measured with a 896 × 512 sub stream: 10 pictures per second, about 0.8 Mbit/s, the first picture after about 5 seconds.

## Privacy

Addresses, passwords and the Home Assistant token stay in the hub. The app gets the pictures through the hub and only while the card can be seen. Nothing is stored.

## Tests

```
DATA_DIR=$(mktemp -d) PYTHONPATH=/path/to/familienhub/backend pytest
```
