import Foundation

public enum DaemonClientError: Error, Equatable {
    case badStatus(Int)
}

/// Talks to the SolixManager daemon over its local HTTP interface.
///
/// The menu bar app never opens Bluetooth itself: a power station accepts a
/// single connection, and the daemon holds it.
public struct DaemonClient: Sendable {
    public static let defaultURL = URL(string: "http://127.0.0.1:8377")!

    public let baseURL: URL
    public let token: String?

    public init(baseURL: URL = DaemonClient.defaultURL, token: String? = nil) {
        self.baseURL = baseURL
        self.token = token
    }

    /// Reads the address from `SOLIXMANAGER_URL` and the token from
    /// `SOLIXMANAGER_TOKEN`, falling back to the daemon's defaults.
    public static func fromEnvironment(_ environment: [String: String]) -> DaemonClient {
        let url = environment["SOLIXMANAGER_URL"].flatMap(URL.init(string:)) ?? defaultURL
        let token = environment["SOLIXMANAGER_TOKEN"].flatMap { $0.isEmpty ? nil : $0 }
        return DaemonClient(baseURL: url, token: token)
    }

    func request(_ path: String, timeout: TimeInterval) -> URLRequest {
        var request = URLRequest(url: baseURL.appendingPathComponent(path))
        request.timeoutInterval = timeout
        if let token {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    public func devices() async throws -> [Device] {
        let (data, response) = try await URLSession.shared.data(
            for: request("api/v1/devices", timeout: 10))
        try DaemonClient.check(response)
        return try JSONDecoder().decode([Device].self, from: data)
    }

    /// Power stations found but not connected yet, such as ones awaiting approval.
    public func pending() async throws -> [PendingDevice] {
        let (data, response) = try await URLSession.shared.data(
            for: request("api/v1/pending", timeout: 10))
        try DaemonClient.check(response)
        return try JSONDecoder().decode([PendingDevice].self, from: data)
    }

    /// Live updates. The stream ends, or throws, when the daemon goes away.
    public func events() -> AsyncThrowingStream<ServerEvent, Error> {
        // The daemon sends a keep-alive every 15 seconds; silence for much
        // longer than that means the connection is dead.
        let streamRequest = request("api/v1/stream", timeout: 45)
        return AsyncThrowingStream { continuation in
            let task = Task {
                do {
                    let (bytes, response) = try await URLSession.shared.bytes(for: streamRequest)
                    try DaemonClient.check(response)
                    var parser = SSEParser()
                    for try await line in bytes.lines {
                        if let event = parser.feed(line) {
                            continuation.yield(event)
                        }
                    }
                    continuation.finish()
                } catch {
                    continuation.finish(throwing: error)
                }
            }
            continuation.onTermination = { _ in task.cancel() }
        }
    }

    private static func check(_ response: URLResponse) throws {
        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard status == 200 else { throw DaemonClientError.badStatus(status) }
    }
}
