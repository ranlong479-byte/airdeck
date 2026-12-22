import SwiftUI

@main
struct AirDeckApp: App {
    @State private var client = AirDeckClient()

    var body: some Scene {
        WindowGroup {
            Group {
                if client.config == nil {
                    PairingView(client: client)
                } else {
                    MainControlView(client: client)
                }
            }
            .preferredColorScheme(.dark)
        }
    }
}
