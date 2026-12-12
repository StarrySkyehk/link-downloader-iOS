import SwiftUI

@main
struct LinkDownloaderApp: App {
    @StateObject private var vm = AppViewModel()
    @Environment(\.scenePhase) private var scenePhase

    var body: some Scene {
        WindowGroup {
            RootView(vm: vm)
                .onOpenURL { url in
                    vm.handleIncomingURL(url)
                }
        }
        .onChange(of: scenePhase) { newPhase in
            if newPhase == .active {
                vm.refreshGreeting()
                vm.refreshBiliIfOffline()
                vm.pan.checkBatches()
            }
        }
    }
}
