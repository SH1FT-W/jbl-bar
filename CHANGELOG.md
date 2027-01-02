# Changelog

## Unreleased

- **Added: battery powered speakers show as off while they sleep** (#21, thanks to @pfefferle). A Cove P1 goes to sleep when it is not used
  and then does not answer. Its entities now show off instead of unavailable, and come back when it wakes up. The
  speaker is recognised by the model in its device description, whatever its name is; the model is also part of the
  diagnostics. After a restart of Home Assistant a sleeping speaker stays unavailable until it
  wakes up.

## 26.12.10 – 31.12.2026

- **Added: maximum volume for the media player slider** (#17, thanks to @auyer). Most bars are already loud at a fraction of their range, so
  the slider was hard to use for small changes. A new setting, `number.<bar>_max_volume` under **Configuration** on the
  device page and also under **Configure**, sets the bar volume that the slider's 100 % stands for (default 100,
  unchanged). Volume up and down still move the bar by 3, as one press on the remote.
  The volume number entity and the announcement volume stay in the bar's own scale. The media player has a new
  attribute `device_volume` with the bar's real volume, which can be above the maximum when set in the app or by remote.
- **README:** a paused film on the TV or HDMI input is not visible to the bar (#19), and a new section lists companion
  integrations (#16).

## 26.12.9 – 22.12.2026

- **Fixed: a scene sets all EQ bands.** A scene, or one action with several EQ bands as target, kept only the last
  band: every band was sent on its own together with the old values of the others. Bands set at the same moment now go
  to the bar in one command.
- **Fixed: adding a bar by its address while it is also discovered.** As long as the discovered bar was not confirmed,
  entering its address ended with "already in progress".
- **Changed: a wrong address stays in the form.** After "cannot connect" in setup or Reconfigure the typed address was
  gone; now it stays and can be corrected.

## 26.12.8 – 22.12.2026

- **Changed: a source the bar does not have is an error.** `media_player.select_source` with a wrong name was sent to
  the bar and shown as done. Now a message lists the possible sources. Upper and lower case no longer matter, and
  `HDMI1` to `HDMI3` select a single input.
- **Fixed: one dropped connection no longer makes everything unavailable.** When the bar answered its state but
  dropped a settings request (EQ, sleep timer, rear speakers and so on), all entities became unavailable until the
  next poll and the log showed an unexpected error. The last settings now stay and are read again.
- **Fixed: Dolby Atmos and the audio format end in standby.** Switched off during a film, "Dolby Atmos" stayed on and
  the audio format stayed until something else played. In standby they are now off and unknown.

## 26.12.7 – 20.12.2026

- **Changed: the rear speakers are named in your language.** Their devices were always called "Rear Speaker Left"
  and "Rear Speaker Right", now they follow the language of Home Assistant (English, German, Dutch, French, Italian
  or Spanish). Entity IDs stay the same, a name you gave the device yourself stays as well.
- **Fixed: error messages in English.** A few messages from the bar's answers ("no JSON answer", "unexpected
  answer", "no XML answer") and some log lines were still in German.
- **Changed: diagnostics show the options.** The announcement volume and whether a callback URL is set are now part
  of the diagnostics; the callback URL itself is left out.

## 26.12.6 – 20.12.2026

- **Added: Dutch, French, Italian and Spanish.** Setup, options, entity names and messages are now also available
  in these languages.

## 26.12.5 – 20.12.2026

- **Fixed: an EQ change no longer jumps back.** The bar reports a new EQ only about 4 seconds after it took it, but
  the integration read it back after one second. The preset and the bands then showed the old values for up to a
  minute, and changing a second band in that time sent the old value of the first one along. The integration now
  waits up to 10 seconds for the bar to confirm the change.
- **Changed: EQ and sleep timer say when the bar is in standby.** In standby the bar accepts a new EQ preset, an EQ
  band or a sleep timer without keeping it, so the change silently vanished. Home Assistant now shows a message to
  turn the bar on first. Turning the sleep timer off still works in standby.
- **Changed: hints in the setup dialogs.** Adding a bar suggests a fixed address in the router, and Reconfigure
  explains what it is for.
- **Fixed: Reconfigure names a device without a MAC address as not a JBL bar.** A device at the new address that
  answers without a MAC address was reported as "a different soundbar". It now gets the same message as when adding
  a bar: not a JBL One soundbar.

## 26.12.4 – 06.12.2026

- **Fixed: EQ bands use the range of the JBL One app.** All seven bands now go from −12 to +12 dB. Before they
  stopped at ±6 dB, and the 125 Hz band went down to −9 dB (#14).
- **Fixed: no rear speaker entities on bars without rear speakers.** A bar without rears (such as the Bar 300) still
  answers the rear commands, so it got the rear volume select, the rear volume sensor and the rear button. They now
  only appear on bars that report rear speakers. On such a bar the three entities stay behind as no longer provided
  and can be deleted (#14).
- **Fixed: ready for Home Assistant 2027.12.** Home Assistant 2026.12 logs two deprecation warnings because the
  integration used the device info like a dictionary (setting the MAC connection and registering the bar). It now
  passes the fields directly. Thanks to @dutch-erik (#15).

## 26.12.3 – 03.12.2026

- **Fixed: Reconfigure starts a bar that was waiting for its old address.** Since 26.12.2 a new address entered
  under Reconfigure was saved, but an entry that could not reach the bar at the old address only picked it up at its
  next automatic retry. It now starts with the new address right away.

## 26.12.2 – 03.12.2026

- **Changed: the audio format survives a restart.** The bar reports the audio format only when it changes, so after
  a restart of Home Assistant the sensor and the media player's `audio_format` attribute stayed unknown until the
  next change. They now show the last format while the bar is on, until the bar reports a new one. In standby they
  stay unknown, as nothing plays (#13).
- **Fixed: ready for Home Assistant 2026.12.** A new address (rediscovered or entered under Reconfigure) made the
  config flow reload the entry, which Home Assistant no longer wants for an entry with an update listener (it logged
  "has an update listener and should use it for scheduling a reload"). The update listener now reloads for a new
  address as well as for a new callback URL, and the flow only saves the address. Thanks to @matanmesika (#12).

## 26.12.1 – 02.12.2026

- **New: rear volume sensor** `sensor.jbl_bar_1000_rear_volume`. The rear volume select stays unavailable while the
  rears are docked, because the bar ignores the setting then, but the bar keeps reporting the level it remembered.
  The sensor shows that level (muted, low, medium or high) at all times, so a dashboard can show it with the rears
  docked.
- **Renamed: Night mode is now Night listening** (Nacht-Hörfunktion in German), the name the JBL One app uses for the
  same setting (`setPersonalListeningMode`): bar and subwoofer muted, only the detached rears play. The entity ID
  `switch.jbl_bar_1000_nightmode` stays the same (#10).
- **Fixed: smart mode could not be switched on the Bar 1300 MK2.** That bar rejects the command unless it also gets
  the manual sound mode, so the switch now sends the full set (`auto_mode_switch`, `manual_mode`, `status`) on bars
  that report the manual mode, and keeps the manual mode as it is (#9).
- **New: sound mode** as `select.jbl_bar_1000_sound_mode` (standard, music or movie), on bars that report it, such as
  the Bar 1300 MK2. A manual sound mode only plays with smart mode off, so choosing one turns smart mode off (#9).

## 26.11.10 – 19.11.2026

- **New: callback URL** under **three dots > Configure**. The bar reports the audio format by calling Home
  Assistant, and the address handed to it was always `http://<IP>:<port>` (or the internal URL, but only if that is
  an IP address). With Home Assistant serving HTTPS only, that address does not answer, so the audio format stayed
  unknown, and Home Assistant refuses an IP address as internal URL in that case. Enter the address of something the
  bar reaches over plain http that forwards to Home Assistant, for example a reverse proxy, and the integration
  reloads and subscribes with it. Empty keeps the automatic address (#8).
- **New: a warning in the log** when Home Assistant serves HTTPS only and no callback URL is set (#8).

## 26.11.9 – 12.11.2026

- **New: the source sensor names the HDMI input.** `sensor.jbl_bar_1000_source` now shows `hdmi_1`, `hdmi_2` or
  `hdmi_3` (HDMI 1 to HDMI 3) when the bar reports which input is selected, and `hdmi` only when it does not, for
  example right after choosing HDMI in the source select until the bar answers. Automations that check the sensor for
  `hdmi` need the new values; the source select and the media player keep showing `hdmi` and `HDMI` (#7).

## 26.11.8 – 12.11.2026

- **New: Next HDMI input** as `button.jbl_bar_1000_hdmi`, the same ID as in `jbl_integration`. It sends the
  remote's HDMI key, which steps through the HDMI inputs. Choosing HDMI as the source always goes to the last used
  input (#7).
- **New: HDMI 1, HDMI 2 and HDMI 3** as `button.jbl_bar_1000_hdmi_1` to `_hdmi_3`, switching straight to one input.
  Disabled by default, because not every bar has three HDMI inputs. The source select and sensor still show all of
  them as `hdmi` (#7).

## 26.11.7 – 10.11.2026

- **Fixed: EQ bands in the wrong order.** The bands from 1 kHz up were listed before 125 Hz on the device page. They
  are now all named in Hz (`EQ 1000 Hz` instead of `EQ 1 kHz`), so Home Assistant lists them from 125 Hz to 8000 Hz.
  Entity IDs stay the same (#6).

## 26.11.6 – 08.11.2026

- **New: Power-on and playback time** as `sensor.jbl_bar_1000_power_on_time` and `_playback_time`, the bar's own
  lifetime counters, on bars that report them.
- The Auracast high quality switch from the 26.11.6 beta is gone again: the bar 1000 MK2 did not accept the command (#4).
- The diagnostics download no longer asks the bar for the extra settings from 26.11.5.

## 26.11.5 – 08.11.2026

- **New: Broadcast for detached rear speakers.** Bars that report the feature (seen in the JBL One app on the
  BAR 1000 MK2 with OneOS 4.0) get `select.jbl_bar_1000_broadcast` with off, mono and stereo (#4).
- **New: Rear volume** `select.jbl_bar_1000_rear_volume` with muted, low, medium and high. Available while the
  rear speakers are detached, because the bar ignores it while they are docked (#4).
- **New: Deep sleep switch** on bars that report the feature.
- The diagnostics download lists what the bar reports as supported features and asks it once, read-only, for a few
  settings that have no entity yet.
- **Back: `sensor.jbl_bar_1000_play_medium`** with the same ID as in `jbl_integration`. It shows what the bar
  plays, including streams like `AIRPLAY` or `CAST`, which the source sensor and the media player cannot show
  because they only know the inputs TV, HDMI and Bluetooth. Disabled by default, as before.

## 26.11.4 – 07.11.2026

- **Fix:** The battery of a rear speaker no longer shows 255 percent. An empty rear speaker reports 255 when it has
  no reading, which now shows up as "unknown" until the speaker reports a real value again (#3).
- **Fix:** Bars that leave their MAC address out of the network announcement (seen on the BAR 800) are found
  automatically again. The MAC then comes from the bar itself, so these bars show up under discovered devices and
  a new IP address is taken over (#2).

## 26.11.3 – 06.11.2026

- **Fix:** After an announcement from standby the bar stays in standby again. Coming back from network playback,
  the bar switches to the previous input only a few seconds after the command, and that switch woke it again right
  after the restored standby. Standby now waits until the bar shows the input again (at most 15 seconds).

## 26.11.2 – 06.11.2026

- **Fix:** Commands to the bar (for example turning it on) and the restore after an announcement (source, volume,
  standby) no longer fail now and then with "Server disconnected". The bar's web server closes an idle connection
  after about 6 seconds, but Home Assistant's connection pool kept reusing it for up to 15 seconds. Every request
  now asks the bar to close the connection after its answer.
- **Fix:** The audio format (sensor and media player attribute) is empty again when nothing comes in. The bar sends
  the codec as blanks then, which showed up as an empty-looking value instead of "unknown".
- Two pairs of entities had the same name: the new source select is called "Input" ("Eingang") now, next to the
  "Source" sensor, and the Atmos button "Next Atmos level" ("Nächste Atmos-Stufe"), next to the "Atmos level"
  sensor. Entity IDs stay the same.

## 26.11.1 – 06.11.2026

- **New: announcements.** The media player can play media now (`media_player.play_media`, media browser for audio
  from media sources), so `tts.speak` and other announcements come out of the bar. With `announce` the bar is woken
  from standby and unmuted if needed, plays the announcement and then gets its source (TV, HDMI, Bluetooth), volume,
  mute and standby back. An own volume for announcements can be set in the integration's options (0 keeps the
  current volume). Playback goes through the bar's UPnP media renderer (AVTransport `SetAVTransportURI` + `Play`).
  Since 26.11.1b2 the UPnP commands use their own connection each time: the bar drops a second request on a reused
  connection, so in 26.11.1b1 playback and announcements failed with "Server disconnected".
- **New: input as a select.** `select.jbl_bar_1000_source` switches between TV, HDMI and Bluetooth with
  `select.select_option`, the same as `media_player.select_source`, but easier to find in automations and dashboards.
- **Fix:** If the bar is set up with a host name and its IP address changes (DHCP), its UPnP events (audio format)
  get through again without reloading the integration: an event from an unknown address makes the integration look
  up the name again (at most once a minute). Bars set up with an IP address were already covered (zeroconf updates
  the address and reloads the entry).
- **Fix:** The UPnP event subscription is renewed before the timeout the bar granted runs out, also for short
  timeouts (before, anything under 90 seconds lapsed before the renewal). After a failed subscription the next
  attempt now comes after 5 minutes as documented (was 4).

## 26.10.3 – 19.10.2026

- **Fix:** If Home Assistant starts while the bar is in standby, the settings and the rear speakers (battery, docked, connected) are read right away again instead of staying unavailable until the bar is switched on. In standby the settings are refreshed once a minute; playback is still not polled.

## 26.10.2 – 19.10.2026

- **Fix:** Unknown entries in the bar's lists (EQ presets, rear speakers) no longer cause an error while reading the settings; valid entries are kept.
- UPnP events without a length header are now capped at 64 KB while reading (before, the limit only applied with Content-Length).
- If unsubscribing from the UPnP events fails with a network error while unloading, this now only shows up in the debug output instead of as an error in the log.
- **Fix:** An EQ band the bar does not report now gives an understandable error message instead of a crash.
- **Fix:** The media player's "Audio format" attribute is translated again (the translation key was switched off).
- **Fix:** If the bar is set up with a host name instead of an IP address, its UPnP events now get through (the sender
  check resolves the name on startup).
- In standby Home Assistant only asks for the power state (no playback or stream queries); after switching on,
  playback and settings are read right away.
- The event route checks whether the entry is loaded; finding the own IP address no longer blocks the event loop;
  the SSL context is built once and shared; the UNSUBSCRIBE response is released.
- Tests use fictitious addresses, MAC, serial number and metadata.
- Tooling: GitHub checks (ruff, mypy, translations, pytest with a coverage threshold, hassfest, weekly against
  the latest Home Assistant), `tools/pruefe-uebersetzungen.py`, `tools/next-version` from the shared template; template
  leftovers (ruff `dev/**`, mypy astral, pytest markers) removed.

## 26.10.1 – 16.10.2026

- **New version numbers:** From now on the version counts **year.month.number of the release in that month**: `26.10.1` is the first release in October 2026, next month starts again at `.1` (for example `26.11.1`). The jump from `1.0.1` to `26.10.1` is intentional: Home Assistant recognises `26.10.1` as newer, and the update shows up as usual.

## 1.0.1 – 13.10.2026
- Checked against the Integration Quality Scale (self-assessed platinum, see `quality_scale.yaml`).
- Download diagnostics (without IP address, MAC address and serial number).
- Rear speakers that only show up after startup get their entities without a reload; rears the bar
  no longer reports can be deleted.
- Error messages translated (English and German).
- A single connection dropout no longer makes the entities "unavailable" right away.
- README: troubleshooting, removal, more limitations. Type checking with `mypy --strict`.

## 1.0.0 – 07.10.2026
- First version: a rewrite replacing `jbl_integration` (same entity IDs), media player, true power state,
  audio sync, sleep timer, feedback tones, source, Dolby Atmos sensor, Atmos level; UPnP events in the background.
