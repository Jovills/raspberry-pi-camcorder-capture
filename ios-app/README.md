# Optional iPhone app

You don't need this: the phone page in the main guide does the same, for free. This is for people who want a native app and have a Mac with Xcode.


Controls the Raspberry Pi recorder: live picture, record/stop, recordings
(play or save to Photos), settings, and turning the Pi off. It joins the
Pi's own Wi-Fi by itself, so it works outdoors with no other Wi-Fi.

## What you need
- A Mac with Xcode 15 or newer, and an iPhone on iOS 16 or newer
- A free Apple ID works. Apps signed this way stop opening after 7 days;
  connect the iPhone and press Run again to renew. A paid developer account
  ($99/year) makes it last a year.

## Build it (about 10 minutes)
1. Xcode > File > New > Project > iOS > App. Name: Camcorder. Interface: SwiftUI.
2. Delete the ContentView.swift and CamcorderApp.swift that Xcode made, then
   drag the three .swift files from the Camcorder folder into the project
   (tick "Copy items if needed").
3. Click the project > target Camcorder > Info tab, and add these keys
   (hover a row and click +):
   - Privacy - Local Network Usage Description:
     "Finds the camcorder recorder on your Wi-Fi."
   - Privacy - Photo Library Additions Usage Description:
     "Saves recordings to Photos."
   - App Transport Security Settings > Allow Local Networking: YES
4. Signing & Capabilities tab: choose your Team (your Apple ID), then
   + Capability > Hotspot Configuration.
5. Plug in the iPhone, pick it at the top of Xcode, and press Run.
   The first time, on the iPhone: Settings > General > VPN & Device
   Management > trust your Apple ID. On iOS 16+, also turn on
   Settings > Privacy & Security > Developer Mode.

If Xcode says your account can't use Hotspot Configuration, remove that
capability. Everything else still works; join the "Camcorder" network once
in Settings > Wi-Fi instead, and the iPhone remembers it.

## First use
1. At home, with the iPhone on the same Wi-Fi as the Pi, open the app.
   It finds the Pi and remembers the Pi's own Wi-Fi name and password.
2. Outdoors, switch the Pi on and wait about a minute. It finds no known
   Wi-Fi and starts its own "Camcorder" network. Open the app and tap
   Join Camcorder Wi-Fi.

The iPhone may say the network has no internet. That's expected; the app
still works, and mobile data keeps working for other apps.
