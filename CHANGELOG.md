# Changelog

## [0.7.2](https://github.com/mj1306/MeshAI/compare/v0.7.1...v0.7.2) (2026-09-20)


### Bug Fixes

* MacOS window issue ([926666a](https://github.com/mj1306/MeshAI/commit/926666a4af71df8f9260dbb60e148028c3eece15))

## [0.7.1](https://github.com/mj1306/MeshAI/compare/v0.7.0...v0.7.1) (2026-09-20)


### Bug Fixes

* **audio:** load openwakeword 0.4 and 0.6 ([#64](https://github.com/mj1306/MeshAI/issues/64)) ([9f0d2bb](https://github.com/mj1306/MeshAI/commit/9f0d2bb6db260ca631db79ac3f32e143797f67d2))

## [0.7.0](https://github.com/mj1306/MeshAI/compare/v0.6.0...v0.7.0) (2026-09-19)


### Features

* **console:** collapse to widget, sphere states, spotify playlists ([#62](https://github.com/mj1306/MeshAI/issues/62)) ([9849f82](https://github.com/mj1306/MeshAI/commit/9849f825b9dcac6ee8400d05c38c6bd86babb4ab))

## [0.6.0](https://github.com/mj1306/MeshAI/compare/v0.5.0...v0.6.0) (2026-09-18)


### Features

* **console:** model picker in the input pill ([#56](https://github.com/mj1306/MeshAI/issues/56)) ([e18d4e3](https://github.com/mj1306/MeshAI/commit/e18d4e3f9466da0a86566622b4429f7e987aa4eb))

## [0.5.0](https://github.com/mj1306/MeshAI/compare/v0.4.0...v0.5.0) (2026-09-18)


### Features

* **console:** connections page with sign-in, permissions and tool switches ([#54](https://github.com/mj1306/MeshAI/issues/54)) ([2476e22](https://github.com/mj1306/MeshAI/commit/2476e2261bfa7b97b7a7fa41a2d7ae3aec914762))

## [0.4.0](https://github.com/mj1306/MeshAI/compare/v0.3.2...v0.4.0) (2026-09-17)


### Features

* **console:** attachments, review queue, skills, voice controls ([#50](https://github.com/mj1306/MeshAI/issues/50)) ([83601e3](https://github.com/mj1306/MeshAI/commit/83601e3a06f881711b34e3ae0faa61cdd74d68bc))

## [0.3.2](https://github.com/mj1306/MeshAI/compare/v0.3.1...v0.3.2) (2026-09-15)


### Bug Fixes

* **release:** keep uv.lock in step with the version bump ([#39](https://github.com/mj1306/MeshAI/issues/39)) ([0e445d7](https://github.com/mj1306/MeshAI/commit/0e445d791257988a03c289e998dda5adb6a20060))
* **release:** refresh uv.lock on the release PR itself ([#42](https://github.com/mj1306/MeshAI/issues/42)) ([b954571](https://github.com/mj1306/MeshAI/commit/b954571a2a1796d31ea1b862ba7391d8806f8ed5))

## [0.3.1](https://github.com/mj1306/MeshAI/compare/v0.3.0...v0.3.1) (2026-09-15)


### Performance Improvements

* **llm:** enable prompt caching on Claude, log TTFT and TTS timings ([#37](https://github.com/mj1306/MeshAI/issues/37)) ([88ba561](https://github.com/mj1306/MeshAI/commit/88ba5614dec56aec980579490e8c128006522d12))

## [0.3.0](https://github.com/mj1306/MeshAI/compare/v0.2.0...v0.3.0) (2026-09-15)


### Features

* **documents:** add read_pdf ([adf3936](https://github.com/mj1306/MeshAI/commit/adf3936b17356af3e85676c3a968540c13ab1a48))
* **mcp:** support third-party and remote MCP servers, skip them if they fail ([9d52c7e](https://github.com/mj1306/MeshAI/commit/9d52c7e602f4f840580c267a344fffb1118d0e77))
* **mcp:** third-party servers + notes, documents and tv ([33e3677](https://github.com/mj1306/MeshAI/commit/33e367737266248b3b3792e23fc26875bd6727fe))
* **notes:** add Obsidian notes server (list + read only for now) ([6663595](https://github.com/mj1306/MeshAI/commit/6663595b05e73607b1505c0f4b56afff4515c5d1))
* **tv:** add Google Cast server to play and control stuff on the TV ([2f274f5](https://github.com/mj1306/MeshAI/commit/2f274f5aaeab6d7debc6af32a4bf36bf63fc002c))

## [0.2.0](https://github.com/mj1306/MeshAI/compare/v0.1.0...v0.2.0) (2026-09-01)


### Features

* add functionality for browser and app launch MacOS ([3488769](https://github.com/mj1306/MeshAI/commit/3488769a2847c33a02384dda1c37c3fb0300e3eb))
* add Gmail draft integration with OAuth ([9bcc342](https://github.com/mj1306/MeshAI/commit/9bcc3422c473c6490bca74f2e80f454b7168d366))
* add Gmail draft integration with OAuth ([3601e41](https://github.com/mj1306/MeshAI/commit/3601e4101ee459c6115a1ec6e91b5b139e7018c9))
* add initial support for MacOS ([24b1b96](https://github.com/mj1306/MeshAI/commit/24b1b964223ae04198a87874546127b10dcfb233))
* add logging for time taken per step (STT, Claude, TTS) ([36cfc19](https://github.com/mj1306/MeshAI/commit/36cfc1960efff32e08bb634aa37dbfd9eb28062a))
* add logging for time taken per step (STT, Claude, TTS) ([9915e03](https://github.com/mj1306/MeshAI/commit/9915e03109ab64cac3cb1e358e63945d75e61304))
* added Youtube Music functionality ([82f9fd8](https://github.com/mj1306/MeshAI/commit/82f9fd8926cb34469f9f67466cb3b62a0bf00e9b))
* added Youtube Music functionality ([4bcd74d](https://github.com/mj1306/MeshAI/commit/4bcd74da1aead6efe5c7b70596ffd907f3b32a4e))
* **audio:** add spoken startup greeting and listening/thinking audio cues ([ae6c394](https://github.com/mj1306/MeshAI/commit/ae6c39463a753297b023a5a6a6f36deb9e39e441))
* **audio:** add spoken startup greeting and listening/thinking audio cues ([824e254](https://github.com/mj1306/MeshAI/commit/824e2549911dd7bf5319b4c3f94cbd3c0d5eefe5))
* **audio:** wake-word detection and VAD auto-stop recording ([71c9b00](https://github.com/mj1306/MeshAI/commit/71c9b0064c0640c1c7372033a021db92575dda47))
* **browser:** add open_url tool for opening a specific page ([d207711](https://github.com/mj1306/MeshAI/commit/d20771181f876e19f2546e3b3916391b29c08797))
* **browser:** add open_url tool for opening a specific page ([d32b997](https://github.com/mj1306/MeshAI/commit/d32b9979a7f2404085869a703fff8472d0b04667))
* **calendar:** add Google Calendar integration, extract shared OAuth client for Gmail+Calendar ([4013ec5](https://github.com/mj1306/MeshAI/commit/4013ec505167d2ef1680f1b0323c929e1fdb23fa))
* **calendar:** add Google Calendar integration, extract shared OAuth… ([ce37842](https://github.com/mj1306/MeshAI/commit/ce3784246697ef25d48e7a3ea07e93838a05fb78))
* **hud:** add Tauri + React floating status widget ([2369243](https://github.com/mj1306/MeshAI/commit/236924391c6551b3fae7f8b371250f6128299740))
* **hud:** add WebSocket server broadcasting Mesh state to the HUD ([cb7e02f](https://github.com/mj1306/MeshAI/commit/cb7e02f9507f7381b17c165c096480d07df30b57))
* **llm:** stream responses incrementally, add retry visibility ([17fc12d](https://github.com/mj1306/MeshAI/commit/17fc12dd9c70230ac7fa521efbf262a155248e44))
* **llm:** stream responses incrementally, add retry visibility ([9bb0e66](https://github.com/mj1306/MeshAI/commit/9bb0e66fabc8e6bebae2d34485d106c0158ae1e5))
* **orchestrator:** wake word, conversation mode, and HUD integration ([70cbce4](https://github.com/mj1306/MeshAI/commit/70cbce4e83606783e383a996f834c3218c413616))
* **stt:** GPU-accelerate faster-whisper on Windows via CUDA ([dbf738a](https://github.com/mj1306/MeshAI/commit/dbf738ad068784dd657aef697bd8a2ccc34b61db))
* support Gemini alongside Claude, add weather tool and web search ([0501a32](https://github.com/mj1306/MeshAI/commit/0501a32d54d7c7574e1f1fc2270d7363fba4d698))
* support Gemini alongside Claude, add weather tool and web search ([24339b5](https://github.com/mj1306/MeshAI/commit/24339b5bb91bc91545cb66804e2353e1685b9b5e))
* **tts:** chunk streamed text into sentences for progressive playback ([4dd9a21](https://github.com/mj1306/MeshAI/commit/4dd9a219986d1e2499a252eec5066df7f962a974))
* **weather:** auto-detect location when the user doesn't name one ([7b33329](https://github.com/mj1306/MeshAI/commit/7b33329664c40059c677b673d5882fdd1c67aa04))
* **weather:** auto-detect location when the user doesn't name one ([384715e](https://github.com/mj1306/MeshAI/commit/384715e3ea573377fc266b74206bc968677634e9))


### Bug Fixes

* Context leak log message for MacOS, only uses Apple Silicon CPU now ([3d06ae3](https://github.com/mj1306/MeshAI/commit/3d06ae385ea642cde9183260964e52c5ccf6f9ba))
* **mcp:** parallelize MCP server startup, fix task-group lifetime ([6cb1231](https://github.com/mj1306/MeshAI/commit/6cb12317e0876719daf8b3ffc9dae6218e4a53cf))
* **mcp:** parallelize MCP server startup, fix task-group lifetime ([a5cd5fb](https://github.com/mj1306/MeshAI/commit/a5cd5fb72e7219dfd8a471e83ffba5e2dd535c30))
* **mcp:** resolve subprocess crash from unconfigured logging writing … ([1df94b2](https://github.com/mj1306/MeshAI/commit/1df94b236be1ef4051bc33df51b4aee090963ac6))
* **mcp:** resolve subprocess crash from unconfigured logging writing to stdout ([233422b](https://github.com/mj1306/MeshAI/commit/233422b4d31fc0b538062714c0254e965438ff0f))
* **spotify:** add OAuth CSRF/PKCE protections and reliability fixes ([78dd0d7](https://github.com/mj1306/MeshAI/commit/78dd0d7b6b5316edf8ac7a8a76bdf8ac5256937c))
* **spotify:** add OAuth CSRF/PKCE protections and reliability fixes ([d0f2a14](https://github.com/mj1306/MeshAI/commit/d0f2a14e05d09fb2fdf06d863fdf1fbe63e78828))
* **tts:** format text before forwarding to tts ([eae3ba6](https://github.com/mj1306/MeshAI/commit/eae3ba648fabf4ecc926ae414f5033c500fcdef5))
* **tts:** format text before forwarding to tts ([71fa091](https://github.com/mj1306/MeshAI/commit/71fa091fe60d88e252a7605e72d99de1c498a4e7))
* Using CoreML instead of CPU ([9d3df87](https://github.com/mj1306/MeshAI/commit/9d3df87d9c5fac1831741beb1053ae9be07c3463))
* Using CoreML instead of CPU ([232b6bb](https://github.com/mj1306/MeshAI/commit/232b6bbdd5b1b620ed190e2dc12d6d89342f6d53))
* **windows:** fix subprocess env gap and app-name matching, dedupe launch logic ([cfa5aee](https://github.com/mj1306/MeshAI/commit/cfa5aee009e98fb6e95fdca20329a1deb140fcdc))


### Documentation

* add README.md with setup instructions ([76437ac](https://github.com/mj1306/MeshAI/commit/76437ac048912c85cc191c30e0808a06fd41d98a))
* add README.md with setup instructions ([b73f9bc](https://github.com/mj1306/MeshAI/commit/b73f9bc737234649ddc208f8e76509ea627cf568))
