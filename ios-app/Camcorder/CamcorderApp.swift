import SwiftUI

@main
struct CamcorderApp: App {
    @StateObject private var rec = Recorder()

    var body: some Scene {
        WindowGroup {
            ContentView()
                .environmentObject(rec)
                .preferredColorScheme(.dark)
        }
    }
}
