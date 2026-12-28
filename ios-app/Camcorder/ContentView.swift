import AVKit
import SwiftUI

private struct Option: Hashable {
    var value: String
    var label: String
}

struct ContentView: View {
    @EnvironmentObject var rec: Recorder
    @State private var playing: VideoFile?
    @State private var showWiFi = false
    @State private var confirmOff = false

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 16) {
                    finder
                    statusLine
                    shutter
                    if !rec.connected {
                        notConnected
                    } else if rec.isIdle {
                        recordings
                        settingsSection
                        Button("Turn off the Pi", role: .destructive) { confirmOff = true }
                            .frame(maxWidth: .infinity, minHeight: 50)
                            .background(panel)
                    }
                }
                .padding()
            }
            .background(Color(red: 0.08, green: 0.09, blue: 0.10).ignoresSafeArea())
            .navigationTitle("Camcorder")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .navigationBarTrailing) {
                    Button { showWiFi = true } label: {
                        Image(systemName: rec.connected ? "wifi" : "wifi.exclamationmark")
                    }
                    .accessibilityLabel("Wi-Fi and connection")
                }
            }
            .sheet(isPresented: $showWiFi) { WiFiView().environmentObject(rec) }
            .sheet(item: $playing) { file in
                if let u = rec.url("/files/\(file.name)") { PlayerView(url: u) }
            }
            .confirmationDialog("Turn off the Pi?", isPresented: $confirmOff, titleVisibility: .visible) {
                Button("Turn off", role: .destructive) { Task { await rec.shutdown() } }
            } message: {
                Text("You need to reconnect its power to start it again.")
            }
            .alert(rec.notice ?? "", isPresented: Binding(
                get: { rec.notice != nil }, set: { if !$0 { rec.notice = nil } })) {
                Button("OK", role: .cancel) {}
            }
        }
        .task { await rec.statusLoop() }
        .task { await rec.previewLoop() }
    }

    private var panel: some View {
        RoundedRectangle(cornerRadius: 10).fill(Color.white.opacity(0.07))
    }

    // MARK: Viewfinder

    private var finder: some View {
        ZStack(alignment: .top) {
            Color.black
            if let image = rec.preview {
                Image(uiImage: image).resizable()
                    .accessibilityLabel("Live picture from the camcorder")
            } else {
                Text(rec.connected
                     ? "No picture yet. Check that the dongle is plugged in and the camcorder is on."
                     : "Not connected")
                    .multilineTextAlignment(.center)
                    .foregroundStyle(.secondary)
                    .padding()
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            if rec.isRecording {
                HStack {
                    HStack(spacing: 6) {
                        Circle().fill(Color(red: 0.94, green: 0.27, blue: 0.18)).frame(width: 12, height: 12)
                        Text("REC")
                    }
                    Spacer()
                    Text(clock(rec.status?.seconds ?? 0))
                }
                .font(.system(.headline, design: .monospaced))
                .shadow(color: .black, radius: 2)
                .padding(12)
            }
        }
        .aspectRatio(rec.settings?.aspect == "16:9" ? 16.0 / 9.0 : 4.0 / 3.0, contentMode: .fit)
        .clipShape(RoundedRectangle(cornerRadius: 10))
    }

    private var statusLine: some View {
        Group {
            if !rec.connected {
                Text("Looking for the recorder…")
            } else if rec.isRecording {
                Text((rec.status?.file ?? "") + (rec.status?.minutes_left.map { ", about \($0) min of space left" } ?? ""))
            } else if rec.state == "saving" {
                Text("Saving the video. Do not unplug the USB stick.")
            } else if let m = rec.status?.message, !m.isEmpty {
                Text(m.prefix(1).uppercased() + m.dropFirst()).foregroundStyle(.orange)
            } else {
                Text(rec.state == "starting" ? "" : "Ready")
            }
        }
        .font(.subheadline)
        .foregroundStyle(.secondary)
        .multilineTextAlignment(.center)
        .frame(minHeight: 36)
    }

    // MARK: Record button

    private var shutter: some View {
        let busy = rec.state == "starting" || rec.state == "saving" || rec.pending
        let on = rec.isRecording
        return VStack(spacing: 8) {
            Button { Task { await rec.toggle() } } label: {
                ZStack {
                    Circle().stroke(Color.white, lineWidth: 4).frame(width: 92, height: 92)
                    RoundedRectangle(cornerRadius: on ? 8 : 39)
                        .fill(Color(red: 0.94, green: 0.27, blue: 0.18))
                        .frame(width: on ? 42 : 78, height: on ? 42 : 78)
                }
            }
            .buttonStyle(.plain)
            .disabled(!rec.connected || busy)
            .opacity(!rec.connected || busy ? 0.35 : 1)
            .accessibilityLabel(on ? "Stop recording" : "Start recording")
            Text(on ? "Stop" : rec.state == "saving" ? "Saving" : rec.state == "starting" ? "Starting" : "Record")
                .font(.headline)
        }
        .animation(.easeInOut(duration: 0.18), value: on)
        .padding(.bottom, 8)
    }

    // MARK: Not connected

    private var notConnected: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("Can't reach the recorder").font(.headline)
            Text("At home: put your iPhone on the same Wi-Fi as the Pi.")
            Text("Outdoors: switch the Pi on, wait about a minute, then join its own Wi-Fi.")
            if rec.hotspot != nil {
                Button("Join \(rec.hotspot!.ssid) Wi-Fi") { Task { await rec.joinPiWiFi() } }
                    .buttonStyle(.borderedProminent)
                    .padding(.top, 4)
            } else {
                Button("Set up Wi-Fi") { showWiFi = true }
                    .buttonStyle(.borderedProminent)
                    .padding(.top, 4)
            }
        }
        .font(.subheadline)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding()
        .background(panel)
    }

    // MARK: Recordings

    private var recordings: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Recordings").font(.headline)
            VStack(spacing: 0) {
                if rec.files.isEmpty {
                    Text("No recordings yet").foregroundStyle(.secondary).padding()
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                ForEach(rec.files) { file in
                    HStack {
                        VStack(alignment: .leading) {
                            Text(file.title)
                            Text(bytes(file.size)).font(.footnote).foregroundStyle(.secondary)
                        }
                        Spacer()
                        if file.playable {
                            Button { playing = file } label: { Image(systemName: "play.fill") }
                                .frame(width: 44, height: 44)
                                .accessibilityLabel("Play \(file.title)")
                            if rec.busyFile == file.name {
                                ProgressView().frame(width: 44, height: 44)
                            } else {
                                Button { Task { await rec.saveToPhotos(file) } } label: {
                                    Image(systemName: "square.and.arrow.down")
                                }
                                .frame(width: 44, height: 44)
                                .disabled(rec.busyFile != nil)
                                .accessibilityLabel("Save \(file.title) to Photos")
                            }
                        } else {
                            Text("Unfinished").font(.footnote).foregroundStyle(.secondary)
                        }
                    }
                    .padding(.horizontal)
                    .padding(.vertical, 4)
                    Divider().padding(.leading)
                }
                Text("\(bytes(rec.free)) free").font(.footnote).foregroundStyle(.secondary)
                    .padding().frame(maxWidth: .infinity, alignment: .leading)
            }
            .background(panel)
        }
    }

    // MARK: Settings

    private var settingsSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text("Settings").font(.headline)
            VStack(spacing: 0) {
                picker("Camcorder type", "standard", [Option(value: "PAL", label: "PAL (Europe)"),
                                                      Option(value: "NTSC", label: "NTSC (US, Japan)")])
                Divider().padding(.leading)
                picker("Connection", "input", inputOptions)
                Divider().padding(.leading)
                picker("Picture shape", "aspect", [Option(value: "4:3", label: "4:3"),
                                                   Option(value: "16:9", label: "16:9")])
            }
            .background(panel)
        }
    }

    private var inputOptions: [Option] {
        let list = rec.settings?.inputs.compactMap { $0.count == 2 ? Option(value: $0[0], label: $0[1]) : nil } ?? []
        if list.isEmpty, let i = rec.settings?.input { return [Option(value: i, label: "Input \(i)")] }
        return list
    }

    private func value(_ key: String) -> String {
        switch key {
        case "standard": return rec.settings?.standard ?? "PAL"
        case "input": return rec.settings?.input ?? "0"
        default: return rec.settings?.aspect ?? "4:3"
        }
    }

    private func picker(_ title: String, _ key: String, _ options: [Option]) -> some View {
        HStack {
            Text(title)
            Spacer()
            Picker(title, selection: Binding(
                get: { value(key) },
                set: { v in Task { await rec.change(key, v) } })) {
                ForEach(options, id: \.self) { Text($0.label).tag($0.value) }
            }
            .pickerStyle(.menu)
        }
        .padding(.horizontal)
        .frame(minHeight: 50)
    }
}

// MARK: Wi-Fi setup

struct WiFiView: View {
    @EnvironmentObject var rec: Recorder
    @Environment(\.dismiss) private var dismiss
    @State private var ssid = "Camcorder"
    @State private var password = ""

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    if let h = rec.hotspot {
                        LabeledContent("Network", value: h.ssid)
                        Button("Join \(h.ssid) Wi-Fi") { Task { await rec.joinPiWiFi(); dismiss() } }
                    } else {
                        Text("Open the app once on the same Wi-Fi as the Pi and it learns the Pi's own network. Or type it below.")
                            .font(.footnote)
                    }
                } header: {
                    Text("Pi's own Wi-Fi (no internet needed)")
                } footer: {
                    Text("The Pi starts this network by itself when it can't find a known Wi-Fi, about a minute after it switches on.")
                }
                Section("Type the network details") {
                    TextField("Network name", text: $ssid)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                    SecureField("Password", text: $password)
                    Button("Save") {
                        rec.hotspot = HotspotInfo(ssid: ssid, password: password, address: "10.42.0.1")
                    }
                    .disabled(ssid.isEmpty || password.count < 8)
                }
                Section {
                    TextField("Pi name", text: $rec.hostname)
                        .textInputAutocapitalization(.never).autocorrectionDisabled()
                } header: {
                    Text("At home")
                } footer: {
                    Text("The Pi's hostname, without .local. It's raspberrypi unless you changed it.")
                }
            }
            .navigationTitle("Connection")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } } }
        }
    }
}

// MARK: Player

struct PlayerView: View {
    let url: URL
    @State private var player: AVPlayer?

    var body: some View {
        VideoPlayer(player: player)
            .ignoresSafeArea()
            .onAppear { player = AVPlayer(url: url); player?.play() }
            .onDisappear { player?.pause() }
    }
}

// MARK: Formatting

private func clock(_ s: Int) -> String {
    String(format: "%02d:%02d:%02d", s / 3600, s / 60 % 60, s % 60)
}

private func bytes(_ b: Int64) -> String {
    ByteCountFormatter.string(fromByteCount: b, countStyle: .file)
}
