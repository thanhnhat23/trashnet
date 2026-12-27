# ESP32 device HTTP contract (v1)

Used by both the PC server (`server/`) and the Flutter app (`mobile/`).
All responses are JSON unless noted. Auth: if the device has a key stored
(set during provisioning), every **control** route requires header `X-Key: <key>`.
`GET /status` and `GET /capture` stay open.

## Discovery

| Method | Detail |
|---|---|
| mDNS | Hostname `trashnet-cam.local` / `trashnet-actuator.local`; service `_trashnet._tcp`, TXT `role=cam\|actuator`, `id=<mac>`, `fw=<ver>`, `api=1` |
| UDP | Broadcast to `255.255.255.255:5005` at IP acquisition and every 10 s: `TRASHNET:<CAM\|ACTUATOR>:http://<ip>` |
| Heartbeat | `POST <server>/api/v1/devices/heartbeat` every 15 s: `{role,id,ip,fw,rssi,uptime,heap,state}` |

## Provisioning (SoftAP `TrashNet-CAM-XXXX` / `TrashNet-ACTUATOR-XXXX`, IP `192.168.4.1`)

`POST /wifi` body `{"ssid":"..","pass":"..","key":"<optional device key>","sync":true}` → `{"ok":true,"id":"<mac>"}`, device reboots into STA mode.
On the idle actuator, hold BOOT for 5 seconds and release to reopen setup once. Saved credentials remain in NVS.
The camera starts setup when it has no credentials after sync, after four disconnects, or after 20 seconds without a station IP. A phone connected to the camera hotspot pauses scheduled retries and incoming sync. A direct camera save takes precedence for one boot. Blank advanced fields retain the existing camera key and server URL. The fallback hotspot closes on IP acquisition.
Sharing defaults to enabled on the actuator. Set `sync` to false to opt out. Build both boards with the same private pairing key.
`camera_sync` in actuator status is `idle`, `unconfirmed` or `saved`. A saved acknowledgement confirms persistence only. Check camera connectivity separately.

## ESP32-CAM

| Route | Port | Notes |
|---|---|---|
| `GET /status` | 80 | `{role:"cam", id, fw, ip, rssi, uptime, heap, stream_port:81, flash:bool, res, quality, brownout_boot:bool}` |
| `GET /capture?res=svga&q=10&warmup=2` | 80 | `image/jpeg`. `warmup` discards up to six frames before capture. Only `/flash` changes the LED. |
| `GET /flash?on=1` | 80 | `{flash:bool}` (control) |
| `POST /cam?res=..&q=..&sharp=..&denoise=..` | 80 | Persist sensor tuning (control) |
| `GET /stream` | 81 | `multipart/x-mixed-replace` MJPEG; separate server so `/capture` never blocks |

`res`: `qvga`, `vga`, `svga`, `xga`. `q`: 4..63 (lower is better quality).

The camera also includes `brownout_boot` in its heartbeat. It reports the reset reason for the current boot. Older builds omit it.

## Actuator

| Route | Notes |
|---|---|
| `GET /status` | See below |
| `POST /action` `{bin:1..4,label,name}` | `202 {job_id}` if idle, `409 {error:"busy",job_id}` if running |
| `POST /jog` `{dir:1\|-1,ms:int}` | Raw tray jog for calibration; job: 202 `{job_id}` or 409 busy |
| `POST /home/set` | Mark current tray position as Home (bin 1) |
| `GET /calib` / `POST /calib` | Read / write calibration (below), persisted in NVS |
| `POST /calib/neutral` `{us}` | Set tray neutral pulse (µs) while tuning |
| `POST /servo` `{dump:1}` / `{lid:"open\|close"}` / `{angle:n}` / `{lid_angle:n}` | Manual servo tests; job: 202 `{job_id}` or 409 busy |
| `POST /rotate` `{bin:1..4}` | Move tray only |
| `POST /scale/tare` | Zero the scale (bin 2 empty, reading stable). `200 {ok}` / `409 {error:"busy"\|"unstable"}` / `400 {error:"no_signal"}` |
| `GET /scale` | `{offset,factor,cal,rev,saved}`: scale data for the server backup |
| `POST /scale/set` `{offset,factor,cal}` | Restore scale data (server backup after a flash erase) |
| `POST /scale/cal` `{grams:10..5000}` | Calibrate with a known mass on the scale (after tare). Same errors as tare |

`GET /status`:

```json
{"role":"actuator","id":"..","fw":"..","state":"idle|moving|dumping|lid|error",
 "boot_id":"deaf1234","reset_reason":"power_on",
 "job_id":"a1b2","job_done":true,"step":"idle","position":1,"cycles_since_home":3,
 "dist_full_cm":12.3,"dist_lid_cm":40.1,"bin1_full":false,"lid_detected":false,
 "needs_home":false,"tray_lost":false,"fill_cm":[null,null,12.3,null],"full":[false,false,false,false],
 "weight_g":42.5,"scale_ok":true,"scale_stable":true,"scale_cal":true,"scale_raw":123456,
 "calib_saved":true,"scale_saved":true,"scale_rev":3,
 "last_item_g":42.0,"last_item_job":"a1b2","scale_bin":2,"lid_bin":3,
 "vbus_mv":0,"rssi":-55,"uptime":123,"heap":123456,"calib_ver":1}
```

`calib` object:

```json
{"neutral_us":1500,"delta_us":250,"t90_fwd_ms":950,"t90_rev_ms":1010,
 "t180_fwd_ms":1850,"t180_rev_ms":1955,"ramp_ms":0,"brake_ms":0,"brake_us":0,"bin4_dir":1,
 "trim_ms":[0,0,0,0],"dump_rest":4,"dump_target":87,"dump_fwd_ms":600,
 "dump_hold_ms":1500,"dump_rev_ms":600,"lid_rest":10,"lid_open":0,
 "lid_settle_ms":400,"lid_hold_ms":2500,"lid_quiet_ms":800,"full_cm":3.0,"lid_cm":3.0,"lid_auto":true,
 "lid_bin":3,"scale_bin":2,"scale_full_g":4000,"scale_min_item_g":2}
```

### Which sensor belongs to which bin

| Bin | Sensor | Full when |
|---|---|---|
| 1 Giấy, 4 Nhựa | none | never reported full |
| 2 Pin & Điện tử | HX711 load cell | weight >= `scale_full_g` (release 100 g below) |
| 3 Rác khác (`lid_bin`) | CB1 (G19/G35) under the lid + CB2 (G21/G34) beside it | CB1 distance <= `full_cm` (3.0 cm); a blind-zone reading (< 2 cm) counts as full |

* `full[]` therefore has at most two `true` entries (bin 3 by distance, bin 2 by weight); `bin1_full` is kept for old clients and is always the flag of bin 1.
* `fill_cm[]` holds the CB1 distance only at the `lid_bin` index; the other entries are `null`. `dist_full_cm` / `dist_lid_cm` are `null` when there is no echo (nothing in range, or not measured yet).
* CB1 always looks into bin 3, wherever the tray is. Rule: `<= full_cm` full, `> full_cm` not full, no hysteresis; the state flips after 3 consecutive readings (1 after a dump into bin 3).
* CB2 (hand over the lid) runs its own ~0.3 s loop; the lid stays open `lid_hold_ms` and the sensor is ignored for `lid_quiet_ms` after any job.
* Server: an item for a full bin is refused with `error:"bin_full"` and kept on the tray; in Auto the server waits until that bin is no longer full, then sorts it. SSE `bin_full` `{bin,full,dist_cm,weight_g}` is sent whenever a bin turns full or empty.

## OTA

`POST /ota` with raw firmware binary (control). Device reboots on success.

## Layout and sort job (`POST /action`)

Accepted jobs include a nonempty `job_id` and a random per-boot `boot_id`. The server only accepts progress and completion for that job. A different boot ID interrupts the wait even if the job IDs match. Older boards fall back to a decrease in uptime. A lost acknowledgement, restart or timeout pauses Auto without replaying the command. Check the physical tray before resuming. The actuator reports the ESP-IDF reset reason in `reset_reason` on every status read.

Four bins around the dump column. Tray angle from bin 1 (`+` = forward): **bin 1 = 0 (front), bin 2 = +90 (right), bin 3 = -90 (left), bin 4 = +180 (back)**.
(`bin4_dir = -1` reaches bin 4 by -180 instead.) A move is the difference of absolute angles, so the tray never turns more than half a turn
and the way back is always the reverse of the way out; the cable is never wound.

| Bin | Job |
|---|---|
| 1 | `dump` (no turn, no lid, no scale) |
| 2 (scale bin) | `preweigh` -> `rotate` +90 -> settle -> `dump` -> wait 600 ms -> `weigh` -> `rotate` back (opposite direction) |
| 3 (lid bin) | `rotate` -90 -> `lid_open` -> settle -> `dump` -> `lid_close` -> `measure` -> `rotate` back |
| 4 | `rotate` 180 -> settle -> `dump` -> `rotate` back |

The lid bin (`lid_bin`, default 3) and the scale bin (`scale_bin`, default 2) are calibration values. Weight = stable reading after the dump minus the stable
reading before the job (`last_item_g`, matched to the job by `last_item_job`; `null` = could not be weighed, never a guess).
HX711 wiring: VCC -> 3V3, GND -> GND, DT -> GPIO32, SCK -> GPIO33. `weight_g` is `null` when `scale_ok` is false. A bin also counts as full
when `weight_g >= scale_full_g` (release at 200 g below).

`step` in `/status` shows the current phase. Every motion (sort, rotate, jog, servo tests, auto lid) is a job in one queue, so motion runs separately from HTTP status polling.
CB1 `full[n]` = distance <= `full_cm` (default 3 cm); CB2 sits on the fixed lid of the lid bin and opens it (tray position does not matter) when distance <= `lid_cm` (default 3 cm).
`needs_home` alone is a reminder after 20 sorts. At boot only a saved Home unlocks the tray. A saved bin 2–4 is a hint, and position 0 means unknown. The actuator sets `tray_lost` for either case and after a manual jog. Sort and rotate return `409 {"error":"needs_home"}` until the operator aligns bin 1 and calls `POST /home/set` while idle. This call returns 409 during a job and 500 if Home cannot be saved.

Tray servo (continuous rotation): after every move the firmware holds the neutral pulse for 60 ms, then **cuts the PWM completely**, like the original firmware. Holding a neutral pulse that is slightly off-centre makes the tray creep forever.
