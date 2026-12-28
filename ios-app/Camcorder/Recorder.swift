import Foundation
import NetworkExtension
import UIKit

struct Status: Decodable {
    var state: String
    var message: String
    var seconds: Int?
    var file: String?
    var minutes_left: Int?
}

struct VideoFile: Decodable, Identifiable, Hashable {
    var name: String
    var size: Int64
    var id: String { name }
    var title: String { name.components(separatedBy: ".").first ?? name }
    var playable: Bool { name.hasSuffix(".mp4") }
}

struct FileList: Decodable {
    var files: [VideoFile]
    var free: Int64
}

struct RecorderSettings: Decodable {
    var standard: String
    var input: String
    var aspect: String
    var inputs: [[String]]
}

struct HotspotInfo: Codable {
    var ssid: String
    var password: String
    var address: String
}

struct RecorderError: LocalizedError {
    var message: String
    var errorDescription: String? { message }
}

private struct APIError: Decodable { var error: String }

/// Talks to the recorder on the Raspberry Pi.
/// Outdoors it uses the Pi's own Wi-Fi (10.42.0.1). At home it uses <hostname>.local.
@MainActor
final class Recorder: ObservableObject {
    @Published var status: Status?
    @Published var connected = false
    @Published var preview: UIImage?
    @Published var files: [VideoFile] = []
    @Published var free: Int64 = 0
    @Published var settings: RecorderSettings?
    @Published var notice: String?
    @Published var busyFile: String?
    @Published var pending = false
    @Published var hotspot: HotspotInfo? {
        didSet { UserDefaults.standard.set(try? JSONEncoder().encode(hotspot), forKey: "hotspot") }
    }
    @Published var hostname: String {
        didSet { UserDefaults.standard.set(hostname, forKey: "hostname"); base = nil }
    }

    private(set) var base: URL?

    private let session: URLSession = {
        let c = URLSessionConfiguration.ephemeral
        c.timeoutIntervalForRequest = 4
        c.waitsForConnectivity = false
        return URLSession(configuration: c)
    }()

    init() {
        hostname = UserDefaults.standard.string(forKey: "hostname") ?? "raspberrypi"
        if let d = UserDefaults.standard.data(forKey: "hotspot") {
            hotspot = try? JSONDecoder().decode(HotspotInfo.self, from: d)
        }
    }

    var state: String { status?.state ?? "" }
    var isIdle: Bool { state == "ready" || state == "error" }
    var isRecording: Bool { state == "recording" }

    func url(_ path: String) -> URL? {
        base.flatMap { URL(string: $0.absoluteString + path) }
    }

    // MARK: Requests

    private func check(_ data: Data, _ response: URLResponse) throws {
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        guard (200..<300).contains(http.statusCode) else {
            let msg = (try? JSONDecoder().decode(APIError.self, from: data))?.error
            throw RecorderError(message: msg ?? "The recorder answered with error \(http.statusCode)")
        }
    }

    private func get<T: Decodable>(_ path: String, from root: URL? = nil) async throws -> T {
        guard let root = root ?? base, let u = URL(string: root.absoluteString + path) else {
            throw URLError(.cannotConnectToHost)
        }
        let (data, response) = try await session.data(from: u)
        try check(data, response)
        return try JSONDecoder().decode(T.self, from: data)
    }

    @discardableResult
    private func post(_ path: String, _ body: [String: String] = [:]) async -> Bool {
        guard let u = url(path) else { return false }
        var req = URLRequest(url: u)
        req.httpMethod = "POST"
        req.setValue("1", forHTTPHeaderField: "X-Camcorder")   // the Pi requires this header
        req.httpBody = try? JSONSerialization.data(withJSONObject: body)
        do {
            let (data, response) = try await session.data(for: req)
            try check(data, response)
            return true
        } catch {
            notice = error.localizedDescription
            return false
        }
    }

    // MARK: Loops, started by the main view

    func statusLoop() async {
        var wasIdle = false
        while !Task.isCancelled {
            if let s: Status = try? await get("/api/status") {
                status = s
                if !connected { connected = true; wasIdle = false }
                if isIdle && !wasIdle { await refresh() }
                wasIdle = isIdle
            } else {
                connected = false
                await findRecorder()
            }
            try? await Task.sleep(nanoseconds: 700_000_000)
        }
    }

    func previewLoop() async {
        while !Task.isCancelled {
            if connected, let u = url("/preview.jpg?\(Date().timeIntervalSince1970)"),
               let result = try? await session.data(from: u),
               (result.1 as? HTTPURLResponse)?.statusCode == 200,
               let image = UIImage(data: result.0) {
                preview = image
                try? await Task.sleep(nanoseconds: 180_000_000)
            } else {
                if !connected { preview = nil }
                try? await Task.sleep(nanoseconds: 1_000_000_000)
            }
        }
    }

    private func findRecorder() async {
        var candidates = [URL(string: "http://10.42.0.1")!]
        if let home = URL(string: "http://\(hostname).local") { candidates.append(home) }
        for c in candidates {
            if let _: Status = try? await get("/api/status", from: c) {
                base = c
                // On the home network, learn the Pi's own Wi-Fi for use outdoors
                if c.host != "10.42.0.1", let info: HotspotInfo = try? await get("/api/hotspot") {
                    hotspot = info
                }
                return
            }
        }
    }

    func refresh() async {
        if let list: FileList = try? await get("/api/files") {
            files = list.files
            free = list.free
        }
        settings = try? await get("/api/settings")
    }

    // MARK: Actions

    func toggle() async {
        pending = true
        UIImpactFeedbackGenerator(style: .medium).impactOccurred()
        await post(isRecording ? "/api/stop" : "/api/start")
        try? await Task.sleep(nanoseconds: 1_200_000_000)
        pending = false
    }

    func change(_ key: String, _ value: String) async {
        if await post("/api/settings", [key: value]) {
            settings = try? await get("/api/settings")
        }
    }

    func shutdown() async {
        if await post("/api/shutdown") {
            notice = "The Pi is turning off. Wait 10 seconds before you unplug the power."
        }
    }

    func saveToPhotos(_ file: VideoFile) async {
        guard let u = url("/files/\(file.name)?download") else { return }
        busyFile = file.name
        defer { busyFile = nil }
        do {
            let (tmp, response) = try await session.download(from: u)
            try check(Data(), response)
            let dest = FileManager.default.temporaryDirectory.appendingPathComponent(file.name)
            try? FileManager.default.removeItem(at: dest)
            try FileManager.default.moveItem(at: tmp, to: dest)
            UISaveVideoAtPathToSavedPhotosAlbum(dest.path, nil, nil, nil)
            notice = "\(file.title) saved to Photos"
        } catch {
            notice = "Could not save \(file.title): \(error.localizedDescription)"
        }
    }

    /// Joins the Pi's own Wi-Fi network, so no other Wi-Fi is needed.
    func joinPiWiFi() async {
        guard let h = hotspot else {
            notice = "Open the app once on the same Wi-Fi as the Pi, or type its network details."
            return
        }
        let config = NEHotspotConfiguration(ssid: h.ssid, passphrase: h.password, isWEP: false)
        config.joinOnce = false
        do {
            try await NEHotspotConfigurationManager.shared.apply(config)
            base = URL(string: "http://10.42.0.1")
        } catch {
            let e = error as NSError
            if e.domain == NEHotspotConfigurationErrorDomain,
               e.code == NEHotspotConfigurationError.alreadyAssociated.rawValue {
                base = URL(string: "http://10.42.0.1")
            } else if e.domain == NEHotspotConfigurationErrorDomain,
                      e.code == NEHotspotConfigurationError.userDenied.rawValue {
                return
            } else {
                notice = "Could not join \(h.ssid). Check that the Pi is on, or join it in Settings > Wi-Fi."
            }
        }
    }
}
