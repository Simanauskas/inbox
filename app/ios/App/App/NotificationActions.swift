import Foundation
import UIKit
import UserNotifications
import Security

// Answering from the notification itself, without opening Inbox:
//  - every message: "Atsakyti" (type a reply on the notification)
//  - Donna's cards: A Siųsti / B / C (other wordings) / Atšaukti, plus a typed reply
// The server (Sygnal, inbox_apns.py) sets the category; the reply goes straight to the Matrix server
// with the sign-in the web app keeps here (Keychain). Everything else goes on to Capacitor as before.

enum InboxSession {
    private static let service = "fit.simas.inbox.session"
    static func save(_ json: [String: String]) {
        guard let data = try? JSONSerialization.data(withJSONObject: json) else { return }
        let base: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: "matrix"]
        SecItemDelete(base as CFDictionary)
        var add = base
        add[kSecValueData as String] = data
        add[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock // usable from the lock screen after the first unlock
        SecItemAdd(add as CFDictionary, nil)
    }
    static func load() -> [String: String]? {
        let q: [String: Any] = [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service, kSecAttrAccount as String: "matrix",
                                kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]
        var out: AnyObject?
        guard SecItemCopyMatching(q as CFDictionary, &out) == errSecSuccess, let data = out as? Data else { return nil }
        return (try? JSONSerialization.jsonObject(with: data)) as? [String: String]
    }
    static func clear() {
        SecItemDelete([kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service] as CFDictionary)
    }
}

final class NotificationActions: NSObject, UNUserNotificationCenterDelegate {
    static let shared = NotificationActions()
    weak var next: UNUserNotificationCenterDelegate? // Capacitor's handler: taps that open the app, foreground display

    static func registerCategories() {
        let reply = UNTextInputNotificationAction(identifier: "reply", title: "Atsakyti", options: [],
                                                  textInputButtonTitle: "Siųsti", textInputPlaceholder: "Žinutė")
        func choice(_ i: Int, _ title: String, destructive: Bool = false) -> UNNotificationAction {
            UNNotificationAction(identifier: "choice.\(i)", title: title, options: destructive ? [.destructive] : [])
        }
        var cats: Set<UNNotificationCategory> = [UNNotificationCategory(identifier: "inbox-msg", actions: [reply], intentIdentifiers: [], options: [])]
        // Donna's cards: n = how many other wordings she offered (0–2). Choice order matches the server's.
        for n in 0...2 {
            var acts: [UNNotificationAction] = [choice(0, n > 0 ? "A · Siųsti" : "Taip")]
            if n >= 1 { acts.append(choice(1, "B")) }
            if n >= 2 { acts.append(choice(2, "C")) }
            acts.append(UNNotificationAction(identifier: "choice.cancel", title: "Atšaukti", options: [.destructive]))
            acts.append(UNTextInputNotificationAction(identifier: "reply", title: "Atsakyti Donnai", options: [],
                                                      textInputButtonTitle: "Siųsti", textInputPlaceholder: "Ką daryti?"))
            cats.insert(UNNotificationCategory(identifier: "donna-card-\(n)", actions: acts, intentIdentifiers: [], options: []))
        }
        UNUserNotificationCenter.current().setNotificationCategories(cats)
    }

    /// Put ourselves in front of whatever handler is set now (Capacitor's), keeping it as `next`.
    static func install() {
        let center = UNUserNotificationCenter.current()
        if let current = center.delegate, current !== shared { shared.next = current }
        center.delegate = shared
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let id = response.actionIdentifier
        let info = response.notification.request.content.userInfo
        guard id == "reply" || id.hasPrefix("choice."), let room = info["room_id"] as? String else {
            if let next = next, next.responds(to: #selector(UNUserNotificationCenterDelegate.userNotificationCenter(_:didReceive:withCompletionHandler:))) {
                next.userNotificationCenter?(center, didReceive: response, withCompletionHandler: completionHandler)
            } else { completionHandler() }
            return
        }
        var content: [String: Any]
        if id == "reply", let text = (response as? UNTextInputNotificationResponse)?.userText.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
            content = ["msgtype": "m.text", "body": text]
        } else if id.hasPrefix("choice."), let choices = info["donna_choices"] as? [[String: Any]] {
            let key = String(id.dropFirst("choice.".count))
            let pick: [String: Any]? = key == "cancel" ? choices.first { ($0["yes"] as? Bool) == false } : Int(key).flatMap { $0 < choices.count ? choices[$0] : nil }
            guard let ch = pick else { completionHandler(); return }
            let label = ((ch["label"] as? String) ?? "").trimmingCharacters(in: CharacterSet(charactersIn: "„“"))
            content = ["msgtype": "m.text", "body": label, "fit.simas.donna.choice": ch]
        } else { completionHandler(); return }
        let task = UIApplication.shared.beginBackgroundTask(withName: "inbox-reply", expirationHandler: nil)
        Self.send(room: room, content: content, readEvent: info["event_id"] as? String) {
            UIApplication.shared.endBackgroundTask(task)
            completionHandler()
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        if let next = next, next.responds(to: #selector(UNUserNotificationCenterDelegate.userNotificationCenter(_:willPresent:withCompletionHandler:))) {
            next.userNotificationCenter?(center, willPresent: notification, withCompletionHandler: completionHandler)
        } else { completionHandler([.badge]) }
    }

    /// Send the message, then mark the notified message read (so other devices clear it too).
    static func send(room: String, content: [String: Any], readEvent: String?, done: @escaping () -> Void) {
        guard let s = InboxSession.load(), let base = s["baseUrl"], let token = s["token"] else { done(); return }
        let enc = { (x: String) in x.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? x }
        let txn = "notif\(Int(Date().timeIntervalSince1970 * 1000))"
        guard let url = URL(string: "\(base)/_matrix/client/v3/rooms/\(enc(room))/send/m.room.message/\(txn)") else { done(); return }
        var req = URLRequest(url: url)
        req.httpMethod = "PUT"
        req.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try? JSONSerialization.data(withJSONObject: content)
        URLSession.shared.dataTask(with: req) { _, _, _ in
            guard let ev = readEvent, let rurl = URL(string: "\(base)/_matrix/client/v3/rooms/\(enc(room))/receipt/m.read/\(enc(ev))") else { done(); return }
            var r = URLRequest(url: rurl)
            r.httpMethod = "POST"
            r.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            r.setValue("application/json", forHTTPHeaderField: "Content-Type")
            r.httpBody = "{}".data(using: .utf8)
            URLSession.shared.dataTask(with: r) { _, _, _ in done() }.resume()
        }.resume()
    }
}
