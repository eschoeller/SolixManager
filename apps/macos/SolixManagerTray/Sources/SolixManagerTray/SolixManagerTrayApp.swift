import AppKit
import SolixManagerTrayCore
import SwiftUI

@MainActor
final class Model: ObservableObject {
    @Published var devices: [Device] = []
    @Published var pending: [PendingDevice] = []
    @Published var reachable = false
    @Published var selectedID: String? = UserDefaults.standard.string(forKey: "selectedDevice") {
        didSet { UserDefaults.standard.set(selectedID, forKey: "selectedDevice") }
    }

    let client = DaemonClient.fromEnvironment(ProcessInfo.processInfo.environment)
    private var task: Task<Void, Never>?

    var selected: Device? {
        devices.first { $0.id == selectedID } ?? devices.first
    }

    private var generation = 0

    func start() {
        guard task == nil else { return }
        generation += 1
        let mine = generation
        task = Task { await run(mine) }
    }

    func restart() {
        task?.cancel()
        task = nil
        start()
    }

    /// Follows the daemon for as long as the app runs, reconnecting when it goes away.
    ///
    /// A cancelled run can still be finishing an await when its replacement
    /// starts, so each run only touches the published state while it is current.
    private func run(_ mine: Int) async {
        while !Task.isCancelled, mine == generation {
            do {
                let listed = try await client.devices()
                guard mine == generation else { return }
                devices = listed
                reachable = true
                pending = (try? await client.pending()) ?? []
                for try await event in client.events() {
                    guard mine == generation else { return }
                    if event.type == "pending" || event.type == "state" {
                        let waiting = (try? await client.pending()) ?? []
                        guard mine == generation else { return }
                        pending = waiting
                    }
                    if !apply(event, to: &devices) {
                        let refreshed = try await client.devices()
                        guard mine == generation else { return }
                        devices = refreshed
                    }
                }
            } catch {
                // Fall through to retry: the daemon is not running or was restarted.
            }
            guard mine == generation else { return }
            reachable = false
            try? await Task.sleep(for: .seconds(5))
        }
    }
}

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        // A menu bar app: no Dock icon, no main window.
        NSApp.setActivationPolicy(.accessory)
    }
}

@main
struct SolixManagerTrayApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) private var delegate
    @StateObject private var model = Model()

    var body: some Scene {
        MenuBarExtra {
            MenuContent(model: model)
        } label: {
            MenuBarLabel(model: model)
        }
        .menuBarExtraStyle(.menu)
    }
}

struct MenuBarLabel: View {
    @ObservedObject var model: Model

    var body: some View {
        HStack(spacing: 3) {
            if model.reachable, model.pending.contains(where: { $0.phase == "press_button" }) {
                Image(systemName: "hand.tap")
            } else if model.reachable, let device = model.selected {
                Image(systemName: device.symbolName)
                Text(device.menuBarTitle)
            } else {
                Image(systemName: "bolt.slash")
            }
        }
        .onAppear { model.start() }
    }
}

struct MenuContent: View {
    @ObservedObject var model: Model

    var body: some View {
        if model.reachable {
            ForEach(model.pending) { waiting in
                Text(waiting.message)
            }
            if !model.pending.isEmpty { Divider() }
        }
        if !model.reachable {
            Text("SolixManager is not running")
            Text("Start it with: solixmanager service install")
        } else if let device = model.selected {
            DeviceSection(device: device)
        } else if model.pending.isEmpty {
            Text("No power stations found yet")
            Text("Wake the power station and keep it in range")
        }

        if model.devices.count > 1 {
            Divider()
            Picker("Device", selection: $model.selectedID) {
                ForEach(model.devices) { device in
                    Text(device.name).tag(Optional(device.id))
                }
            }
        }

        Divider()
        Button("Open Dashboard") { NSWorkspace.shared.open(model.client.baseURL) }
            .disabled(!model.reachable)
        Button("Reconnect") { model.restart() }
        Divider()
        Button("Quit SolixManager Tray") { NSApp.terminate(nil) }
            .keyboardShortcut("q")
    }
}

struct DeviceSection: View {
    let device: Device

    var body: some View {
        Text(device.name)
        if !device.isConnected {
            Text("\(humanise(device.state)) (last known values)")
        }
        if let percent = device.batteryPercent {
            let status = device.telemetry["charging_status"]?.string.map(humanise)
            Text("Battery: \(percent)%" + (status.map { " (\($0))" } ?? ""))
        }
        if let remaining = device.timeRemainingText {
            Text(remaining)
        }
        Text("In: \(formatWatts(device.number("power_in")))   Out: \(formatWatts(device.number("power_out")))")
        if let solar = device.number("solar_power_in"), solar > 0 {
            Text("Solar: \(formatWatts(solar))")
        }
        if let temperature = device.number("temperature") {
            Text("Temperature: \(Int(temperature.rounded()))°")
        }
    }
}
