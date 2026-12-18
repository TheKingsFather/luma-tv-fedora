# Luma TV 0.9.0 for macOS

For Intel Macs running macOS 13 or newer. Choose **Settings → Check for app updates** or open the DMG and drag Luma TV to Applications. The app is ad-hoc signed and is not Apple-notarized.

- Press Up from the first row to play a film, browse episodes or see details. Trailer opens YouTube when the provider supplies a video ID.
- Library groups Continue watching, Watchlist, Movies and Series. Use View all for the full list. Posters show viewing progress and provider-supplied 4K, HDR or Dolby Vision labels.
- Live → Programme guide shows Now and Next from loaded catalog metadata in local time. Star a channel to save it. Favourites and the last 20 channel identifiers stay on this Mac. Private viewing skips new history.
- In Settings, choose Liquid Glass, Cinema OLED or Adaptive. The profile shortcut opens Settings.
- Hover over the timeline for a time preview and a nearby frame when available. The player keeps up to 120 thumbnails from the current playback in memory. Cancel the five-second countdown to stop autoplay.

# Luma TV 0.8.2 for macOS

The Android TV prismatic Luma logo now appears in the Mac app, on the launch screen, and in the Dock and Finder. On an Intel Mac with macOS 13 or newer, install from **Settings → Check for app updates**.

# Luma TV 0.8.1 for macOS

- Scroll through poster rows with the arrow keys, go left from the first poster to open **View all**, and return from Details to the same poster. The Home title and backdrop follow focus. Movie posters show IMDb scores when available.
- Montserrat typography and a new launch screen.
- Open audio, subtitles, sources, speed, picture size or the sleep timer in the player's right-hand panel while the video stays visible.
- **Settings → Privacy** controls private viewing, search add-on permissions, optional IMDb lookups, subtitle preloading, cached artwork and a session-only list of up to 32 contacted hosts. Private viewing leaves your existing watch history and library intact and skips new playback progress.
- Account and add-on requests use HTTPS. Video also defaults to HTTPS, with an opt-in for older HTTP sources. Media provider headers stay with their original HTTPS origin through redirects and playlist requests.
- The in-app updater uses public GitHub releases and verifies the package before installation. Choose **Settings → Check for app updates** in 0.6.2 to try it.

This macOS package targets Intel Macs running macOS 13 or newer. The app is ad-hoc signed.

# Luma TV 0.6.2 for macOS

- Use a native, icon-only Back chevron in the window titlebar, directly after the macOS traffic-light controls. It replaces the top-right content pill and the duplicate player Back pill on macOS.
- The titlebar control follows navigation history, works during playback and supports the standard macOS Back keyboard shortcut. Root screens display a disabled chevron.
- Fedora retains its existing Back labels, positions and player controls. AppKit and PyObjC are loaded only on macOS.
- Retains source-picker text wrapping, current stream resolution and verified in-app updates.
