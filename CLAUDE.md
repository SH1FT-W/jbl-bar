# JBL Bar – Projektregeln

HA-Integration (`custom_components/jbl_bar`, Domain `jbl_bar`) für Soundbars der JBL-Bar-Reihe mit JBL One,
entwickelt und geprüft an einer Bar 1000 (der Test-Bar).

- Repo ist **öffentlich**: nichts Persönliches ins Repo (keine Namen, echten IPs/MACs/Seriennummern, Heimnetz-Details,
  lokalen Pfade). Testdaten bleiben fiktiv (192.0.2.x, 02:00:00:00:00:01).
- README, CHANGELOG, Release-Notizen, Issue-Texte und Commit-Texte auf Englisch.

## Protokoll (aus der JBL-One-App 2026-10 ausgelesen, an der Test-Bar geprüft)

- `https://<ip>/httpapi.asp`, POST `command=<name>&payload=<json>`, TLS mit Client-Zertifikat aus
  `custom_components/jbl_bar/certs/` (stammt aus MrBearPresident/JBL_Soundbar, MIT, Lizenztext in `certs/LICENSE` und
  `NOTICE`).
- **`power_state` ist verdreht: "0" = an, "1" = Standby** (Lesen und `setPowerState`).
- Quelle: `getMediaSourceStatus` = gewählter Eingang (auch im Leerlauf), `getStreamingStatus` = was gerade ankommt.
- Nachtmodus-Schalter = „Night Listening“ der App (JBL One 2.9.4, `NightListeningActivity` → `setPersonalListeningMode`,
  Issue #10): Bar und Sub stumm, nur die abgenommenen Rears spielen. Die Bar schaltet es laut App selbst ab, wenn sie
  ausgeht, nach 10 Min. ohne Ton und beim Einschalten von Broadcast. Name daher „Night listening“ / „Nacht-Hörfunktion“.
- Wirken nachweislich: setAudioSync (0–250), setActiveEQ, setPersonalListeningMode, setPureVoiceState, setSmartMode,
  setFeedbackToneConfig, setPowerState, setMediaSource. setSleepTimer wirkt nur im Betrieb, im Standby ignoriert.
  setRearSpeakerVolume ändert nichts, solange die Rears angedockt sind → Auswahl nur abgenommen verfügbar. Stufen 0–3 =
  stumm/leise/mittel/laut abgeleitet (App-Menü ist eine Webansicht außerhalb des APK); abgenommen an der Test-Bar
  (OneOS 3.0) in beide Richtungen geprüft: Setzen aus HA wirkt, Änderung in der App erscheint in HA.
  `setAtmosConfig` ändert nichts → Atmos-Stufe nur per Taste `keyAtmosLevel`.
- Smart Mode an der Bar 1300 MK2 (OneOS 4.0, Issue #9, vom Melder gemessen): `getSmartMode` meldet zusätzlich
  `auto_mode_switch` (0/1), `manual_mode` (1 Standard, 2 Music, 3 Movie) und `support_manual_modes`; `setSmartMode`
  antwortet „unknown command“, solange nicht alle drei Felder (`auto_mode_switch`, `manual_mode`, `status`) dabei sind.
  „unknown command“ heißt dort also auch „Felder fehlen“. Der Schalter schickt alle drei, sobald `manual_mode` gemeldet wird.
- Volle Befehlsliste der App: `EnumCommandMapping` (164 Befehle) + `d9`-Request-Klassen; die Bar 1000 kennt nur einen
  Teil (`getFeatureSupport`), unbekannte Befehle landen in `coordinator.unsupported` und werden nicht mehr gefragt.
- Wiedergabe von URLs (`media_player.play_media`) über AVTransport: belegt nur aus `description.xml` der Test-Bar
  (nur lesend 2026-11-02). **Wiedergabe selbst an der Test-Bar noch ungeprüft**: ob die Bar aus TV/HDMI auf
  Netzwerk umschaltet, im Standby annimmt, nach dem Ende `STOPPED` meldet und `setMediaSource` danach zurückführt.
- HDMI-Eingänge (Issue #7): `setMediaSource` nimmt `HDMI1`/`HDMI2`/`HDMI3` mit error_code 0 an; an der Test-Bar
  (2026-11-11, nur das Gerät an HDMI 1 da, die übrigen aus) wechselte nur HDMI1, HDMI2/3 und die Taste
  `source-hdmi-switch` (aus `jbl_integration`, vom Melder an einer Bar 1000 mit gleicher Firmware als Durchschalten
  bestätigt) blieben auf HDMI1, vermutlich weil die Bar Eingänge ohne Signal überspringt. Einzel-Eingänge daher
  an der Test-Bar ungeprüft, Knöpfe standardmäßig aus; der Melder (Bar 1000, 2026-11-12) bestätigt: HDMI1–3 schalten,
  ohne aktives Gerät bleibt die Bar auf dem aktuellen Eingang (im README unter „Good to know“); `getMediaSourceStatus` meldet den Eingang als HDMI1/2/3.
  Der Quellen-Sensor zeigt daraus `hdmi_1`–`hdmi_3` (nur `hdmi`, wenn die Bar keine Nummer nennt), Auswahl und
  Media-Player bleiben bei `hdmi`, weil `setMediaSource` "HDMI" zum zuletzt genutzten Eingang geht.
- Keep-Alive: httpapi (lighttpd 1.4.69) schließt stille Verbindungen nach ~6 s, HAs Pool nutzt sie bis 15 s →
  jede httpapi-Anfrage mit `Connection: close` (lighttpd antwortet dann selbst mit close). UPnP verträgt gar keine
  zweite Anfrage pro Verbindung → eigene `force_close`-Session. (Gemessen 2026-11-06.)
- Quellwechsel: zwischen TV/HDMI/BT ~0,5 s; aus Netzwerk-Wiedergabe (PlayMedium THIRD-DLNA) erst ~4 s nach
  `setMediaSource`, und dieser Wechsel weckt die Bar aus dem Standby. GetInfoEx `PlayMedium`: TV, HDMI, BLUETOOTH, bei Streams z. B. AIRPLAY, CAST, THIRD-DLNA.
  Auf dem TV-Eingang meldet AVTransport auch ohne Signal `PLAYING`. Pausen der Zuspieler sind dort nicht erkennbar
  (Issue #19, Verlauf der Test-Bar 12/2026 mit Streaming-Box: Box wechselt auf idle und zurück, Bar bleibt auf
  playing, Audioformat unverändert).
- EQ (`setActiveEQ`, Test-Bar 2026-12-06): im Standby antwortet die Bar mit error_code 0, übernimmt aber nichts;
  eingeschaltet zeigte `getEQList` den neuen Wert erst nach ~4 s. Sie speichert jeden Wert ohne Begrenzung (auch ±15),
  die Grenze ±12 dB stammt daher aus der App (Issue #14, Bar 300). Zwei `setActiveEQ` direkt hintereinander: der erste
  ging verloren. Daher hält der Coordinator den gesendeten EQ bis zu 10 s (`EQ_SETTLE`) gegen ältere Antworten,
  und EQ sowie Sleep-Timer melden im Standby einen Fehler (`standby`), statt still verworfen zu werden.
  Nachmessung 2026-12-20 (Test-Bar eingeschaltet, Quelle TV, spielt): der neue EQ stand nach 0,4–0,6 s in `getEQList`
  (3 Messungen), zwei `setActiveEQ` direkt hintereinander kamen beide an (der Endwert enthielt beide Änderungen).
  Verzögerung und Verlust vom 06.12. hängen also vom Zustand der Bar ab. `EQ_SETTLE` bleibt als Schutz: er hält nur
  ältere Antworten zurück und kostet bei einer schnellen Bar nichts.
- Rears: eine Bar ohne Rears (Bar 300, Issue #14, OneOS 3.0) beantwortet `getRearSpeakerStatus` (leere Liste) und
  `getRearSpeakerVolume` (Stufe 2) trotzdem. Bars mit Rears melden das Feature `rear_speaker_status` (Bar 1000, 1000 MK2,
  1300 MK2); Rear-Auswahl, -Sensor und -Taste nur dann oder wenn Rears gelistet sind (`coordinator.has_rears`).
- Broadcast (`FlexListening`) und Deep Sleep sind Produkt-Einstellungen: `getProdSetting` je Schlüssel (`{"FlexListening":""}`),
  `setProdSetting` mit `{"FlexListening":"0|1|2"}` (aus/Mono/Stereo) bzw. `{"DeepSleep":"0|1"}`. Die App zeigt sie nur bei
  `feature_support.flex_listening` bzw. `.deep_sleep` mit `support` "true"; modellabhängige Prüfungen gibt es dafür nicht.
  Nur aus der App belegt, die Test-Bar (OneOS 3.0) meldet beides nicht und kennt `getProdSetting` nicht.
- `getProductUsage`: `product_usage.power_on_duration` / `.playback_duration` in Minuten (an der Test-Bar nachgezählt), Feature
  `product_usage_time`. Auracast-Qualität: `getAuracastSQMode` liest an der MK2 (Feature `auracast_sq_mode`), `setAuracastSQMode`
  mit `{"status":"on|off"}` lehnt sie aber mit „unknown command“ ab (in welchem Modus die Bar dabei war, ist offen; die App zeigt das Menü nur im Bluetooth-Modus und schickt beim Einschalten zusätzlich `keepAlive {"interval":3}`). Deshalb keine Entität, erst wieder auf Nutzerwunsch. `getBassLevel` kennen Bar 1000 und MK2 nicht, `getSubwooferState` antwortet leer.
- GENA-Abo (Audioformat vom Fernseher) läuft als Hintergrund-Task: die alte Integration blockierte damit den
  HA-Start 5 Min. NOTIFY nur von der Bar-IP annehmen.

## Regeln

- Entity-IDs fest `<plattform>.<gerätename>_<key>` (`JBLBarEntity`), kompatibel zur alten Integration –
  Liste in `tests/test_setup.py::LEGACY_IDS`, nie ändern (bestehende Automationen, Dashboards, Energie-Sensoren).
- Rear-Speaker = eigene Geräte mit `via_device_id`.

## Version

`CHANGELOG.md` `## YY.M.N – DD.MM.YYYY`, englisch. Die Versions-Badge im README liest die manifest.json selbst.

## Prüfen

- `python -m pytest -q -p no:logging` in einer venv mit `requirements_test.txt` (Fake-Bar in `tests/common.py`)
- `uvx ruff@0.16.9 check . && uvx ruff@0.16.9 format --check .`, `uvx mypy@2.3.1 --python-executable <venv>/bin/python`
  (Versionen wie in `.github/workflows/pruefung.yml`)
- `python tools/pruefe-uebersetzungen.py` (strings.json gegen translations/*.json)
- CI `pruefung.yml`: dasselbe bei Push/PR auf main, montags zusätzlich gegen die neueste HA; Abdeckungsgrenze 95 %
  (`--cov-fail-under`, bei Bedarf anheben). `hacs.yml`: HACS-Validierung.
- hassfest: `docker run --rm -v "$PWD/custom_components/jbl_bar:/github/workspace/custom_components/jbl_bar" ghcr.io/home-assistant/hassfest`
- Live: in einer Test-HA mit einer echten Bar. Nach Tests die Bar wieder in den Ausgangszustand (meist Standby,
  Quelle TV) setzen.
