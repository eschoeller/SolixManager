import Foundation

/// A telemetry value as the daemon sends it.
public enum JSONValue: Codable, Equatable, Sendable {
    case number(Double)
    case string(String)
    case bool(Bool)
    case null

    public init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode(Double.self) {
            self = .number(value)
        } else {
            self = .string(try container.decode(String.self))
        }
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case .number(let value): try container.encode(value)
        case .string(let value): try container.encode(value)
        case .bool(let value): try container.encode(value)
        case .null: try container.encodeNil()
        }
    }

    public var number: Double? {
        if case .number(let value) = self { return value }
        return nil
    }

    public var string: String? {
        if case .string(let value) = self { return value }
        return nil
    }
}

/// One power station as listed by `/api/v1/devices`.
public struct Device: Codable, Equatable, Identifiable, Sendable {
    public var id: String
    public var model: String
    public var name: String
    public var state: String
    public var lastUpdate: Double?
    public var telemetry: [String: JSONValue]

    enum CodingKeys: String, CodingKey {
        case id, model, name, state, telemetry
        case lastUpdate = "last_update"
    }

    public init(
        id: String, model: String, name: String, state: String,
        lastUpdate: Double? = nil, telemetry: [String: JSONValue] = [:]
    ) {
        self.id = id
        self.model = model
        self.name = name
        self.state = state
        self.lastUpdate = lastUpdate
        self.telemetry = telemetry
    }

    public var isConnected: Bool { state == "connected" }

    public func number(_ key: String) -> Double? { telemetry[key]?.number }

    public var batteryPercent: Int? { number("battery_percentage").map { Int($0.rounded()) } }

    public var isCharging: Bool { telemetry["charging_status"]?.string == "CHARGING" }

    /// What the menu bar shows next to the icon.
    public var menuBarTitle: String {
        guard isConnected, let percent = batteryPercent else { return "–" }
        return "\(percent)%"
    }

    /// The SF Symbol for the menu bar.
    public var symbolName: String {
        guard isConnected, let percent = batteryPercent else { return "bolt.slash" }
        if isCharging { return "battery.100percent.bolt" }
        switch percent {
        case 88...: return "battery.100percent"
        case 63..<88: return "battery.75percent"
        case 38..<63: return "battery.50percent"
        case 13..<38: return "battery.25percent"
        default: return "battery.0percent"
        }
    }

    /// Time until empty or full, in words, or nil if the device does not say.
    public var timeRemainingText: String? {
        guard let hours = number("time_remaining"), hours > 0 else { return nil }
        let minutes = Int((hours * 60).rounded())
        let text = minutes < 60 ? "\(minutes) min" : "\(minutes / 60) h \(minutes % 60) min"
        return isCharging ? "\(text) until full" : "\(text) remaining"
    }
}

public func formatWatts(_ value: Double?) -> String {
    guard let value else { return "–" }
    return "\(Int(value.rounded())) W"
}

/// Turns words such as `NOT_CONNECTED` into "Not connected".
public func humanise(_ text: String) -> String {
    let lower = text.replacingOccurrences(of: "_", with: " ").lowercased()
    return lower.prefix(1).uppercased() + lower.dropFirst()
}

/// A power station the daemon has found but not connected to yet.
public struct PendingDevice: Codable, Equatable, Identifiable, Sendable {
    public var name: String
    public var model: String
    public var phase: String
    public var retryIn: Int?

    enum CodingKeys: String, CodingKey {
        case name, model, phase
        case retryIn = "retry_in"
    }

    public var id: String { name + model }

    /// What to tell the person at the menu bar.
    public var message: String {
        switch phase {
        case "press_button":
            return "\(name): press its Bluetooth button once to approve this Mac"
        case "waiting_to_retry":
            return "\(name): not approved yet, asking again shortly"
        default:
            return "\(name): connecting…"
        }
    }
}
