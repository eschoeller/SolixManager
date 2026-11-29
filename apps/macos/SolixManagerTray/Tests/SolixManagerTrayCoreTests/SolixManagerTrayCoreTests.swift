import XCTest

@testable import SolixManagerTrayCore

final class SolixManagerTrayCoreTests: XCTestCase {
    private let listing = """
        [{"id": "c200dc", "model": "C200DC", "name": "Anker SOLIX C200 DC",
          "state": "connected", "last_update": 1800000000.5,
          "telemetry": {"battery_percentage": 87, "power_in": 0, "power_out": 12,
                        "charging_status": "DISCHARGING", "is_display_on": true,
                        "time_remaining": 4.3, "timestamp_remaining": null}}]
        """

    private func devices() throws -> [Device] {
        try JSONDecoder().decode([Device].self, from: Data(listing.utf8))
    }

    func testDecodesDeviceListing() throws {
        let device = try XCTUnwrap(devices().first)
        XCTAssertEqual(device.id, "c200dc")
        XCTAssertEqual(device.lastUpdate, 1_800_000_000.5)
        XCTAssertEqual(device.batteryPercent, 87)
        XCTAssertEqual(device.telemetry["is_display_on"], .bool(true))
        XCTAssertEqual(device.telemetry["timestamp_remaining"], .null)
        XCTAssertEqual(device.telemetry["charging_status"]?.string, "DISCHARGING")
    }

    func testMenuBarTitleAndSymbol() throws {
        var device = try XCTUnwrap(devices().first)
        XCTAssertEqual(device.menuBarTitle, "87%")
        XCTAssertEqual(device.symbolName, "battery.75percent")
        XCTAssertEqual(device.timeRemainingText, "4 h 18 min remaining")

        device.telemetry["charging_status"] = .string("CHARGING")
        XCTAssertEqual(device.symbolName, "battery.100percent.bolt")
        XCTAssertEqual(device.timeRemainingText, "4 h 18 min until full")

        device.state = "offline"
        XCTAssertEqual(device.menuBarTitle, "–")
        XCTAssertEqual(device.symbolName, "bolt.slash")
    }

    func testSymbolFollowsBatteryLevel() throws {
        var device = try XCTUnwrap(devices().first)
        let expected = [100: "100", 88: "100", 70: "75", 50: "50", 20: "25", 5: "0"]
        for (percent, name) in expected {
            device.telemetry["battery_percentage"] = .number(Double(percent))
            XCTAssertEqual(device.symbolName, "battery.\(name)percent", "\(percent)%")
        }
    }

    func testParserPairsEventWithData() {
        var parser = SSEParser()
        XCTAssertNil(parser.feed("event: telemetry"))
        let event = parser.feed("data: {\"device\": \"c200dc\"}")
        XCTAssertEqual(event?.type, "telemetry")
        XCTAssertEqual(event.map { String(decoding: $0.data, as: UTF8.self) }, "{\"device\": \"c200dc\"}")
    }

    func testParserIgnoresKeepalivesAndBlankLines() {
        var parser = SSEParser()
        XCTAssertNil(parser.feed(": keepalive"))
        XCTAssertNil(parser.feed(""))
        XCTAssertEqual(parser.feed("data: {}")?.type, "message")
    }

    func testTelemetryEventUpdatesDevice() throws {
        var list = try devices()
        let payload = #"{"type": "telemetry", "device": "c200dc", "ts": 1800000100, "telemetry": {"battery_percentage": 60}}"#
        XCTAssertTrue(apply(ServerEvent(type: "telemetry", data: Data(payload.utf8)), to: &list))
        XCTAssertEqual(list[0].batteryPercent, 60)
        XCTAssertEqual(list[0].lastUpdate, 1_800_000_100)
    }

    func testStateEventUpdatesDevice() throws {
        var list = try devices()
        let payload = #"{"type": "state", "device": "c200dc", "state": "offline"}"#
        XCTAssertTrue(apply(ServerEvent(type: "state", data: Data(payload.utf8)), to: &list))
        XCTAssertFalse(list[0].isConnected)
    }

    func testEventForUnknownDeviceAsksForRefresh() throws {
        var list = try devices()
        let payload = #"{"type": "state", "device": "f3800", "state": "connected"}"#
        XCTAssertFalse(apply(ServerEvent(type: "state", data: Data(payload.utf8)), to: &list))
    }

    func testDeviceEventAddsOrReplaces() throws {
        var list: [Device] = []
        let one = Data(listing.dropFirst().dropLast().utf8)
        XCTAssertTrue(apply(ServerEvent(type: "device", data: one), to: &list))
        XCTAssertTrue(apply(ServerEvent(type: "device", data: one), to: &list))
        XCTAssertEqual(list.count, 1)
    }

    func testClientReadsEnvironment() {
        let custom = DaemonClient.fromEnvironment([
            "SOLIXMANAGER_URL": "http://192.168.1.5:9000", "SOLIXMANAGER_TOKEN": "secret",
        ])
        XCTAssertEqual(custom.baseURL.absoluteString, "http://192.168.1.5:9000")
        XCTAssertEqual(custom.token, "secret")
        XCTAssertEqual(custom.request("api/v1/devices", timeout: 1).value(forHTTPHeaderField: "Authorization"), "Bearer secret")

        let standard = DaemonClient.fromEnvironment([:])
        XCTAssertEqual(standard.baseURL, DaemonClient.defaultURL)
        XCTAssertNil(standard.token)
    }

    func testPendingDeviceDecodesAndExplainsItself() throws {
        let json = #"[{"name": "Anker SOLIX C200 DC", "model": "C200DC", "device": null, "phase": "press_button", "retry_in": null, "confirmation_window": 180, "attempts": 0}, {"name": "Two", "model": "C200DC", "device": "c200dc", "phase": "waiting_to_retry", "retry_in": 42, "confirmation_window": 180, "attempts": 3}]"#
        let pending = try JSONDecoder().decode([PendingDevice].self, from: Data(json.utf8))
        XCTAssertEqual(pending.count, 2)
        XCTAssertTrue(pending[0].message.contains("press its Bluetooth button"))
        XCTAssertEqual(pending[1].retryIn, 42)
        XCTAssertTrue(pending[1].message.contains("not approved yet"))
    }

    func testFormatting() {
        XCTAssertEqual(formatWatts(12.4), "12 W")
        XCTAssertEqual(formatWatts(nil), "–")
        XCTAssertEqual(humanise("NOT_CONNECTED"), "Not connected")
    }
}
