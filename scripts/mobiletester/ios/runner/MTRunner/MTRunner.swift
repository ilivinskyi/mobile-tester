// The mobile-tester iOS runner: a UI test that never ends and serves XCUITest over local HTTP.
//
// idt starts it with `xcodebuild test-without-building`. The simulator shares the Mac's network, so the
// server on 127.0.0.1:<port> inside the simulator is reachable from idt. On a real device idt connects through
// CoreDevice's tunnel (MT_RUNNER_BIND=tunnel): the server then accepts only connections that come through a
// tunnel interface, never over Wi-Fi, cellular or USB networking directly. Either way every request must carry
// the token idt started it with (MT_RUNNER_TOKEN), so nothing else that can reach the port can drive the device. Every XCUITest call has to run on the main
// thread: the network thread hands each request to the main queue, and the test keeps the main run loop
// spinning until /shutdown.

import Network
import XCTest

final class MTRunner: XCTestCase {
    override func setUp() {
        continueAfterFailure = true
    }

    func testServe() throws {
        let env = ProcessInfo.processInfo.environment
        let port = UInt16(env["MT_RUNNER_PORT"] ?? "") ?? 22087
        let server = try HTTPServer(port: port, tunnelOnly: env["MT_RUNNER_BIND"] == "tunnel",
                                    token: env["MT_RUNNER_TOKEN"] ?? "", handler: Handler())
        // Nobody stops a runner whose session crashed, so it ends by itself when no request comes for a while.
        let patience = TimeInterval(env["MT_RUNNER_IDLE"] ?? "") ?? 1800
        server.start()
        while !server.stopped, Date().timeIntervalSince(server.lastRequest) < patience {
            RunLoop.current.run(mode: .default, before: Date(timeIntervalSinceNow: 0.1))
        }
    }
}

// MARK: - Requests

struct Request {
    let method: String
    let path: String
    let body: [String: Any]
    var token = ""
}

struct Response {
    var status = 200
    var contentType = "application/json"
    var body = Data()

    static func json(_ object: Any, status: Int = 200) -> Response {
        let data = (try? JSONSerialization.data(withJSONObject: object, options: [])) ?? Data("{}".utf8)
        return Response(status: status, body: data)
    }

    static func error(_ message: String, status: Int = 400) -> Response {
        json(["error": message], status: status)
    }
}

final class Handler {
    /// The bundle id of the app whose alert is in front, as of the last look; nil inside: there is none.
    private var alertOwner: String??

    static let springboard = "com.apple.springboard"

    func handle(_ request: Request, server: HTTPServer) -> Response {
        switch (request.method, request.path) {
        case ("GET", "/status"):
            return .json(["ok": true, "runner": "MTRunner", "version": 1])
        case ("GET", "/info"):
            return .json(info())
        case ("POST", "/tree"):
            return tree(request.body)
        case ("GET", "/screenshot"):
            return Response(contentType: "image/png", body: Handler.lit().png)
        case ("POST", "/press"):
            return press(request.body)
        case ("POST", "/drag"):
            return drag(request.body)
        case ("POST", "/rotate"):
            return rotate(request.body)
        case ("POST", "/home"):
            return home()
        case ("POST", "/app"):
            return app(request.body)
        case ("POST", "/shutdown"):
            server.stopped = true
            return .json(["ok": true])
        default:
            return .error("unknown endpoint \(request.method) \(request.path)", status: 404)
        }
    }

    /// A folding iPhone has two screens, and XCTest's main one is the outer one even while it is switched off.
    /// An iPad's second screen is a monitor.
    private static var folds: Bool { UIDevice.current.userInterfaceIdiom == .phone && XCUIScreen.screens.count > 1 }

    /// What the person is looking at, and its size in points the way it is held. A switched-off screen is one flat
    /// black, which makes a far smaller PNG than any picture.
    private static func lit() -> (png: Data, size: CGSize) {
        guard folds else { return (XCUIScreen.main.screenshot().pngRepresentation, UIScreen.main.bounds.size) }
        let shots = XCUIScreen.screens.map { screen -> (png: Data, size: CGSize) in
            let shot = screen.screenshot(), size = shot.image.size
            return (shot.pngRepresentation, CGSize(width: size.width.rounded(), height: size.height.rounded()))
        }
        func detail(_ shot: (png: Data, size: CGSize)) -> CGFloat {
            CGFloat(shot.png.count) / max(1, shot.size.width * shot.size.height)
        }
        return shots.max { detail($0) < detail($1) }!
    }

    /// XCTest's home button does nothing on a folding iPhone: go home the way a person does, with a swipe up
    /// from the bottom edge.
    private func home() -> Response {
        guard Handler.folds else {
            XCUIDevice.shared.press(.home)
            return .json(["ok": true])
        }
        let size = Handler.lit().size
        let springboard = XCUIApplication(bundleIdentifier: Handler.springboard)
        func at(_ y: CGFloat) -> XCUICoordinate { coordinate(springboard, CGVector(dx: size.width / 2, dy: y)) }
        at(size.height - 2).press(forDuration: 0.02, thenDragTo: at(size.height * 0.4),
                                  withVelocity: XCUIGestureVelocity(rawValue: 2000), thenHoldForDuration: 0)
        return .json(["ok": true])
    }

    private static func sides(_ size: CGSize) -> [CGFloat] { [size.width, size.height].map { $0.rounded() }.sorted() }

    private static func numbers(_ frame: CGRect) -> [CGFloat] {
        [frame.origin.x, frame.origin.y, frame.size.width, frame.size.height]
    }

    private func info() -> [String: Any] {
        let screen = UIScreen.main, size = Handler.folds ? Handler.lit().size : screen.bounds.size
        return [
            "os_version": UIDevice.current.systemVersion,
            "model": UIDevice.current.model,
            "screen": [size.width, size.height],
            "scale": screen.scale,
            "locale": Locale.current.identifier,
            "language": Locale.preferredLanguages.first ?? "",
            "languages": Locale.preferredLanguages,
            "device_name": UIDevice.current.name,
        ]
    }

    /// The app the request targets; SpringBoard when none is given (home screen, system alerts).
    private func application(_ body: [String: Any]) -> XCUIApplication {
        XCUIApplication(bundleIdentifier: body["bundle_id"] as? String ?? Handler.springboard)
    }

    private func tree(_ body: [String: Any]) -> Response {
        let app = application(body)
        var result: [String: Any] = ["state": app.state.rawValue]
        do {
            let snapshot = try app.snapshot()
            result["tree"] = serialize(snapshot)
            let layout = layout(of: app, snapshot)
            if let layout { result["layout"] = layout }
            if body["bundle_id"] as? String == Handler.springboard, Handler.folds,
               let screen = layout?["screen"] as? [CGFloat] {
                // XCTest lists the icons of both screens, a part of them where they are on the other one.
                result = ["state": app.state.rawValue, "unreadable": true, "alerts": systemAlerts(app),
                          "tree": ["type": "Application", "frame": [0, 0, screen[0], screen[1]]]]
            }
            alertOwner = .some(Handler.hasAlert(snapshot) ? body["bundle_id"] as? String : nil)
        } catch {
            return .error("snapshot failed: \(error.localizedDescription)", status: 500)
        }
        // System alerts (permissions, notifications) belong to SpringBoard and cover the app.
        let springboard = XCUIApplication(bundleIdentifier: Handler.springboard)
        if body["bundle_id"] as? String != Handler.springboard, springboard.alerts.count > 0 {
            alertOwner = .some(Handler.springboard)
            result["alerts"] = systemAlerts(springboard)
        }
        return .json(result)
    }

    /// Where an app that doesn't fill the screen is: an iPad window, Split View, an iPhone app on an iPad. A snapshot
    /// counts such an app from its own corner, while touches go to points of the screen; a window asked for live
    /// answers in points of the screen. nil for an app that fills the screen, which needs none of these questions;
    /// on a folding iPhone they are always asked, because the app's own size can be that of the other screen.
    private func layout(of app: XCUIApplication, _ snapshot: XCUIElementSnapshot) -> [String: Any]? {
        guard Handler.folds || Handler.sides(snapshot.frame.size) != Handler.sides(UIScreen.main.bounds.size) else {
            return nil
        }
        // SpringBoard itself keeps its upright size when the device is turned; its windows turn.
        let screen = Handler.folds ? Handler.lit().size
            : XCUIApplication(bundleIdentifier: Handler.springboard).windows.firstMatch.frame.size
        // A window that closed meanwhile has an infinite frame, which JSON can't hold.
        let windows = app.windows.allElementsBoundByIndex.map(\.frame).filter { !$0.isNull && !$0.isInfinite }
        return ["screen": [screen.width, screen.height], "windows": windows.map(Handler.numbers)]
    }

    /// SpringBoard's alerts in points of the screen. A snapshot can count them on the upright screen while the
    /// device is held sideways: "Allow" then has the place of "Don't Allow". Asked live, a button is where it is
    /// seen, so the turn that takes the snapshot's button there is the right one for the whole alert.
    private func systemAlerts(_ springboard: XCUIApplication) -> [[String: Any]] {
        springboard.alerts.allElementsBoundByIndex.compactMap { alert -> [String: Any]? in
            guard let snapshot = try? alert.snapshot() else { return nil }
            guard let button = alert.buttons.allElementsBoundByIndex.last, let was = try? button.snapshot().frame else {
                return serialize(snapshot)
            }
            let seen = button.frame
            func miss(_ turn: (CGRect) -> CGRect) -> CGFloat {
                let at = turn(was)
                return abs(at.midX - seen.midX) + abs(at.midY - seen.midY)
            }
            guard miss({ $0 }) > 2 else { return serialize(snapshot) }
            let screen = Handler.folds ? Handler.lit().size : springboard.windows.firstMatch.frame.size
            let turns: [(CGRect) -> CGRect] = [
                { $0 },
                { CGRect(x: screen.width - $0.maxY, y: $0.minX, width: $0.height, height: $0.width) },
                { CGRect(x: $0.minY, y: screen.height - $0.maxX, width: $0.height, height: $0.width) },
                { CGRect(x: screen.width - $0.maxX, y: screen.height - $0.maxY, width: $0.width, height: $0.height) },
            ]
            return serialize(snapshot, turns.min { miss($0) < miss($1) }!)
        }
    }

    private func serialize(_ node: XCUIElementSnapshot, _ turn: (CGRect) -> CGRect = { $0 }) -> [String: Any] {
        let frame = turn(node.frame)
        var out: [String: Any] = [
            "type": typeName(node.elementType),
            "frame": Handler.numbers(frame),
        ]
        if !node.identifier.isEmpty { out["identifier"] = node.identifier }
        if !node.label.isEmpty { out["label"] = node.label }
        if let value = node.value {
            let text = "\(value)"
            if !text.isEmpty { out["value"] = text }
        }
        if let placeholder = node.placeholderValue, !placeholder.isEmpty { out["placeholder"] = placeholder }
        if !node.isEnabled { out["enabled"] = false }
        if node.isSelected { out["selected"] = true }
        if Handler.typesInto.contains(node.elementType), Handler.hasKeyboardFocus(node) { out["focused"] = true }
        if !node.children.isEmpty { out["children"] = node.children.map { serialize($0, turn) } }
        return out
    }

    private static let typesInto: Set<XCUIElement.ElementType> = [.textField, .secureTextField, .textView, .searchField]

    /// XCTest keeps the keyboard's field to itself, so it is asked by name, and only when it knows the name.
    private static func hasKeyboardFocus(_ node: XCUIElementSnapshot) -> Bool {
        let object = node as AnyObject
        guard object.responds(to: NSSelectorFromString("hasKeyboardFocus")) else { return false }
        return object.value(forKey: "hasKeyboardFocus") as? Bool ?? false
    }

    private static let orientations: [String: UIDeviceOrientation] = [
        "portrait": .portrait, "landscape-left": .landscapeLeft, "landscape-right": .landscapeRight,
        "upside-down": .portraitUpsideDown,
    ]

    private func rotate(_ body: [String: Any]) -> Response {
        guard let wanted = Handler.orientations[body["to"] as? String ?? ""] else {
            return .error("rotate needs to: portrait, landscape-left, landscape-right or upside-down")
        }
        XCUIDevice.shared.orientation = wanted
        return .json(["ok": true])
    }

    private func point(_ body: [String: Any], _ x: String, _ y: String) -> CGVector? {
        guard let px = body[x] as? Double, let py = body[y] as? Double else { return nil }
        return CGVector(dx: px, dy: py)
    }

    private static func hasAlert(_ node: XCUIElementSnapshot) -> Bool {
        node.elementType == .alert || node.children.contains(where: hasAlert)
    }

    /// What a touch is measured from. XCTest answers an alert that is in the way of a touch by itself: it pressed
    /// Cancel in the app's own dialog, and the touch landed on what was behind it. A touch measured from the alert
    /// isn't in its way, so every alert is left to the tester. `same`: nothing was touched since the last look but
    /// keys of the keyboard, so the answer is still right.
    private func anchor(_ body: [String: Any], same: Bool) -> XCUIElement {
        if !same || alertOwner == nil {
            let app = application(body), springboard = XCUIApplication(bundleIdentifier: Handler.springboard)
            alertOwner = .some(springboard.alerts.firstMatch.exists ? Handler.springboard
                               : app.alerts.firstMatch.exists ? body["bundle_id"] as? String : nil)
        }
        if let owner = alertOwner ?? nil {
            let alert = XCUIApplication(bundleIdentifier: owner).alerts.firstMatch
            if alert.exists { return alert }
        }
        return application(body)
    }

    /// A coordinate in screen points.
    private func coordinate(_ anchor: XCUIElement, _ offset: CGVector) -> XCUICoordinate {
        var anchor = anchor
        if Handler.folds, let app = anchor as? XCUIApplication { anchor = window(of: app) }
        let origin = anchor is XCUIApplication ? .zero : anchor.frame.origin
        return anchor.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0))
            .withOffset(CGVector(dx: offset.dx - origin.x, dy: offset.dy - origin.y))
    }

    /// On an opened folding iPhone XCTest places an app by the size of the outer screen, but its windows right.
    private func window(of app: XCUIApplication) -> XCUIElement {
        let size = Handler.sides(Handler.lit().size)
        return app.windows.allElementsBoundByIndex.first { Handler.sides($0.frame.size) == size }
            ?? app.windows.firstMatch
    }

    private func press(_ body: [String: Any]) -> Response {
        guard let at = point(body, "x", "y"), let duration = body["duration"] as? Double else {
            return .error("press needs x, y and duration")
        }
        let isKey = body["key"] as? Bool ?? false
        coordinate(anchor(body, same: isKey), at).press(forDuration: duration)
        if !isKey { alertOwner = nil }
        return .json(["ok": true])
    }

    private func drag(_ body: [String: Any]) -> Response {
        guard let from = point(body, "x1", "y1"), let to = point(body, "x2", "y2"),
              let hold = body["hold"] as? Double, let velocity = body["velocity"] as? Double else {
            return .error("drag needs x1, y1, x2, y2, hold and velocity")
        }
        let app = anchor(body, same: false)
        alertOwner = nil
        coordinate(app, from).press(forDuration: hold, thenDragTo: coordinate(app, to),
                                    withVelocity: XCUIGestureVelocity(rawValue: velocity),
                                    thenHoldForDuration: body["end_hold"] as? Double ?? 0)
        return .json(["ok": true])
    }

    private func app(_ body: [String: Any]) -> Response {
        guard let id = body["bundle_id"] as? String, let action = body["action"] as? String else {
            return .error("app needs bundle_id and action")
        }
        let app = XCUIApplication(bundleIdentifier: id)
        switch action {
        case "activate": app.activate()
        case "launch": app.launch()
        case "terminate": app.terminate()
        case "state": break
        default: return .error("unknown app action \(action)")
        }
        return .json(["state": app.state.rawValue])
    }

    private func typeName(_ type: XCUIElement.ElementType) -> String {
        switch type {
        case .any: return "Any"
        case .other: return "Other"
        case .application: return "Application"
        case .group: return "Group"
        case .window: return "Window"
        case .sheet: return "Sheet"
        case .alert: return "Alert"
        case .dialog: return "Dialog"
        case .button: return "Button"
        case .radioButton: return "RadioButton"
        case .checkBox: return "CheckBox"
        case .popUpButton: return "PopUpButton"
        case .menuButton: return "MenuButton"
        case .toolbarButton: return "ToolbarButton"
        case .popover: return "Popover"
        case .keyboard: return "Keyboard"
        case .key: return "Key"
        case .navigationBar: return "NavigationBar"
        case .tabBar: return "TabBar"
        case .tabGroup: return "TabGroup"
        case .toolbar: return "Toolbar"
        case .statusBar: return "StatusBar"
        case .table: return "Table"
        case .tableRow: return "TableRow"
        case .collectionView: return "CollectionView"
        case .slider: return "Slider"
        case .pageIndicator: return "PageIndicator"
        case .progressIndicator: return "ProgressIndicator"
        case .activityIndicator: return "ActivityIndicator"
        case .segmentedControl: return "SegmentedControl"
        case .picker: return "Picker"
        case .pickerWheel: return "PickerWheel"
        case .switch: return "Switch"
        case .toggle: return "Toggle"
        case .link: return "Link"
        case .image: return "Image"
        case .icon: return "Icon"
        case .searchField: return "SearchField"
        case .scrollView: return "ScrollView"
        case .scrollBar: return "ScrollBar"
        case .staticText: return "StaticText"
        case .textField: return "TextField"
        case .secureTextField: return "SecureTextField"
        case .datePicker: return "DatePicker"
        case .textView: return "TextView"
        case .menu: return "Menu"
        case .menuItem: return "MenuItem"
        case .map: return "Map"
        case .webView: return "WebView"
        case .cell: return "Cell"
        case .stepper: return "Stepper"
        case .tab: return "Tab"
        default: return "Other\(type.rawValue)"
        }
    }
}

// MARK: - HTTP

/// Just enough HTTP/1.1 for one local client: one request per connection, JSON or PNG answers.
final class HTTPServer {
    private let listener: NWListener
    private let handler: Handler
    private let tunnelOnly: Bool
    private let token: String
    private let queue = DispatchQueue(label: "mtrunner.http")
    var stopped = false
    /// Read and written on the main thread only.
    private(set) var lastRequest = Date()

    init(port: UInt16, tunnelOnly: Bool, token: String, handler: Handler) throws {
        let parameters = NWParameters.tcp
        parameters.allowLocalEndpointReuse = true
        let endpointPort = NWEndpoint.Port(rawValue: port)!
        if tunnelOnly {
            // The tunnel's address changes with every connection, so listen on all IPv6 addresses and let only
            // tunnel connections in (see admits). No interface-type filter here: iOS reports a tunnel over USB as
            // wired Ethernet, the same type as USB networking itself.
            parameters.requiredLocalEndpoint = NWEndpoint.hostPort(host: "::", port: endpointPort)
        } else {
            parameters.requiredLocalEndpoint = NWEndpoint.hostPort(host: "127.0.0.1", port: endpointPort)
        }
        listener = try NWListener(using: parameters)
        self.tunnelOnly = tunnelOnly
        self.token = token
        self.handler = handler
    }

    func start() {
        listener.newConnectionHandler = { [weak self] connection in
            guard let self else { return }
            guard self.tunnelOnly else {
                connection.start(queue: self.queue)
                self.receive(connection, buffer: Data())
                return
            }
            connection.stateUpdateHandler = { state in
                guard case .ready = state else { return }
                if HTTPServer.admits(connection) {
                    self.receive(connection, buffer: Data())
                } else {
                    NSLog("MTRunner refused a connection from \(connection.endpoint) via "
                          + "\(connection.currentPath?.availableInterfaces.map { "\($0.name):\($0.type)" } ?? [])")
                    connection.cancel()
                }
            }
            connection.start(queue: self.queue)
        }
        listener.stateUpdateHandler = { [weak self] state in
            guard let self else { return }
            NSLog("MTRunner listener \(state) on port \(self.listener.port?.rawValue ?? 0)\(self.tunnelOnly ? " (tunnel only)" : "")")
        }
        listener.start(queue: queue)
    }

    /// A connection through CoreDevice's tunnel: from a unique local IPv6 address (fc00::/7, which the
    /// tunnel uses) on a tunnel interface (utun), not on Wi-Fi (en0), cellular (pdp_ip) or USB networking.
    static func admits(_ connection: NWConnection) -> Bool {
        guard case let .hostPort(host, _) = connection.endpoint, case let .ipv6(address) = host,
              let first = address.rawValue.first, first & 0xFE == 0xFC else { return false }
        guard let interfaces = connection.currentPath?.availableInterfaces, !interfaces.isEmpty else { return false }
        return interfaces.allSatisfy { $0.name.hasPrefix("utun") }
    }

    private func receive(_ connection: NWConnection, buffer: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 1 << 20) { [weak self] data, _, done, error in
            guard let self else { return }
            var buffer = buffer
            if let data { buffer.append(data) }
            if let request = HTTPServer.parse(buffer) {
                DispatchQueue.main.async {
                    self.lastRequest = Date()
                    let response = request.token == self.token
                        ? self.handler.handle(request, server: self) : .error("wrong or missing token", status: 401)
                    self.send(response, on: connection)
                }
            } else if done || error != nil {
                connection.cancel()
            } else {
                self.receive(connection, buffer: buffer)
            }
        }
    }

    /// A complete request, or nil while headers or body are still arriving.
    static func parse(_ data: Data) -> Request? {
        guard let headerEnd = data.range(of: Data("\r\n\r\n".utf8)) else { return nil }
        let head = String(decoding: data[..<headerEnd.lowerBound], as: UTF8.self)
        let lines = head.components(separatedBy: "\r\n")
        let start = lines.first?.split(separator: " ") ?? []
        guard start.count >= 2 else { return Request(method: "BAD", path: "", body: [:]) }
        var length = 0
        var token = ""
        for line in lines.dropFirst() {
            let parts = line.split(separator: ":", maxSplits: 1)
            guard parts.count == 2 else { continue }
            let value = parts[1].trimmingCharacters(in: .whitespaces)
            switch parts[0].lowercased() {
            case "content-length": length = Int(value) ?? 0
            case "x-mt-token": token = value
            default: break
            }
        }
        let bodyData = data[headerEnd.upperBound...]
        guard bodyData.count >= length else { return nil }
        let body = (try? JSONSerialization.jsonObject(with: Data(bodyData.prefix(length)))) as? [String: Any] ?? [:]
        return Request(method: String(start[0]), path: String(start[1]), body: body, token: token)
    }

    private func send(_ response: Response, on connection: NWConnection) {
        let reason = response.status == 200 ? "OK" : "Error"
        let head = "HTTP/1.1 \(response.status) \(reason)\r\nContent-Type: \(response.contentType)\r\n"
            + "Content-Length: \(response.body.count)\r\nConnection: close\r\n\r\n"
        connection.send(content: Data(head.utf8) + response.body, completion: .contentProcessed { _ in
            connection.cancel()
        })
    }
}
