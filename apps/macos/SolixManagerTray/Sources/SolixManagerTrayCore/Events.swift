import Foundation

/// One event from the daemon's live stream.
public struct ServerEvent: Equatable, Sendable {
    public let type: String
    public let data: Data

    public init(type: String, data: Data) {
        self.type = type
        self.data = data
    }
}

/// Parses the daemon's Server-Sent Events, one line at a time.
///
/// `URLSession`'s line sequence drops empty lines, so the blank line that
/// normally ends an event never arrives. The daemon always sends `event:`
/// followed by a single `data:` line, so an event is complete at its data line.
public struct SSEParser: Sendable {
    private var pendingType: String?

    public init() {}

    public mutating func feed(_ line: String) -> ServerEvent? {
        if line.isEmpty || line.hasPrefix(":") { return nil }
        if let value = SSEParser.value(of: "event", in: line) {
            pendingType = value
            return nil
        }
        if let value = SSEParser.value(of: "data", in: line) {
            let event = ServerEvent(type: pendingType ?? "message", data: Data(value.utf8))
            pendingType = nil
            return event
        }
        return nil
    }

    private static func value(of field: String, in line: String) -> String? {
        guard line.hasPrefix(field + ":") else { return nil }
        let rest = line.dropFirst(field.count + 1)
        return String(rest.hasPrefix(" ") ? rest.dropFirst() : rest)
    }
}

private struct TelemetryPayload: Decodable {
    let device: String
    let ts: Double
    let telemetry: [String: JSONValue]
}

private struct StatePayload: Decodable {
    let device: String
    let state: String
}

/// Applies a stream event to the device list.
///
/// Returns false when the event refers to a device that is not in the list,
/// which means the list should be fetched again.
@discardableResult
public func apply(_ event: ServerEvent, to devices: inout [Device]) -> Bool {
    let decoder = JSONDecoder()
    switch event.type {
    case "device":
        guard let device = try? decoder.decode(Device.self, from: event.data) else { return true }
        if let index = devices.firstIndex(where: { $0.id == device.id }) {
            devices[index] = device
        } else {
            devices.append(device)
        }
        return true
    case "telemetry":
        guard let payload = try? decoder.decode(TelemetryPayload.self, from: event.data) else {
            return true
        }
        guard let index = devices.firstIndex(where: { $0.id == payload.device }) else {
            return false
        }
        devices[index].telemetry = payload.telemetry
        devices[index].lastUpdate = payload.ts
        return true
    case "state":
        guard let payload = try? decoder.decode(StatePayload.self, from: event.data) else {
            return true
        }
        guard let index = devices.firstIndex(where: { $0.id == payload.device }) else {
            return false
        }
        devices[index].state = payload.state
        return true
    default:
        return true
    }
}
