import Foundation
import Capacitor
import Intents
import UIKit
import Photos
import PhotosUI
import UniformTypeIdentifiers

// Shared with the Share extension (same App Group).
let inboxAppGroup = "group.fit.simas.inbox"

@objc(InboxSharePlugin)
public class InboxSharePlugin: CAPPlugin, CAPBridgedPlugin {
    public let identifier = "InboxSharePlugin"
    public let jsName = "InboxShare"
    public let pluginMethods: [CAPPluginMethod] = [
        CAPPluginMethod(name: "getPendingShare", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "clearShare", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "donate", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "recentPhotos", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "exportAssets", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "manageLimitedPhotos", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "openSettings", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "takeAssistantRequest", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "setSession", returnType: CAPPluginReturnPromise),
        CAPPluginMethod(name: "isMacApp", returnType: CAPPluginReturnPromise),
    ]

    // Running on a Mac (Apple silicon) rather than an iPhone/iPad: the web app switches to mouse/trackpad ways.
    @objc func isMacApp(_ call: CAPPluginCall) {
        call.resolve(["mac": ProcessInfo.processInfo.isiOSAppOnMac])
    }

    // The Matrix sign-in, kept in the Keychain so a reply typed on a notification can be sent
    // without opening the app. Empty token = signed out (removed).
    @objc func setSession(_ call: CAPPluginCall) {
        if let token = call.getString("token"), !token.isEmpty, let base = call.getString("baseUrl") {
            InboxSession.save(["baseUrl": base, "token": token, "userId": call.getString("userId") ?? ""])
        } else {
            InboxSession.clear()
        }
        call.resolve()
    }

    // "Ask Donna" (AssistantIntent.swift): tell the web app while it runs; when Inbox was
    // closed, the web app asks with takeAssistantRequest once it has loaded.
    override public func load() {
        NotificationCenter.default.addObserver(forName: assistantRequested, object: nil, queue: .main) { [weak self] _ in
            self?.notifyListeners("assistant", data: [:])
        }
    }

    @objc func takeAssistantRequest(_ call: CAPPluginCall) {
        let defaults = UserDefaults(suiteName: inboxAppGroup)
        let at = defaults?.double(forKey: assistantRequestKey) ?? 0
        defaults?.removeObject(forKey: assistantRequestKey)
        call.resolve(["pending": at > 0 && Date().timeIntervalSince1970 - at < 60])
    }

    private var sharesDir: URL? {
        FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: inboxAppGroup)?.appendingPathComponent("Shares", isDirectory: true)
    }

    // What the Share extension left: { id, conversation?, items: [{ path?, name, type, text? }] }
    @objc func getPendingShare(_ call: CAPPluginCall) {
        guard let dir = sharesDir else { call.resolve([:]); return }
        let manifest = dir.appendingPathComponent("pending.json")
        guard let data = try? Data(contentsOf: manifest),
              var json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { call.resolve([:]); return }
        if var items = json["items"] as? [[String: Any]] {
            for i in items.indices {
                if let rel = items[i]["file"] as? String { items[i]["path"] = dir.appendingPathComponent(rel).path }
            }
            json["items"] = items
        }
        call.resolve(json)
    }

    @objc func clearShare(_ call: CAPPluginCall) {
        if let dir = sharesDir { try? FileManager.default.removeItem(at: dir) }
        call.resolve()
    }

    // "You messaged this person": iOS then suggests them, with Inbox's badge, at the top of
    // the share sheet. key = the Inbox chat (p:<person> / r:<room>).
    @objc func donate(_ call: CAPPluginCall) {
        guard let key = call.getString("key"), let name = call.getString("name") else { call.resolve(); return }
        var image: INImage? = nil
        if let b64 = call.getString("image"), let data = Data(base64Encoded: b64) { image = INImage(imageData: data) }
        let person = INPerson(personHandle: INPersonHandle(value: key, type: .unknown), nameComponents: nil,
                              displayName: name, image: image, contactIdentifier: nil, customIdentifier: key)
        let intent = INSendMessageIntent(recipients: [person], outgoingMessageType: .outgoingMessageText, content: nil,
                                         speakableGroupName: INSpeakableString(spokenPhrase: name), conversationIdentifier: key,
                                         serviceName: nil, sender: nil, attachments: nil)
        if let image = image { intent.setImage(image, forParameterNamed: \.speakableGroupName) }
        INInteraction(intent: intent, response: nil).donate { _ in call.resolve() }
    }

    // --- Attach sheet (like Telegram): the newest photos and videos, straight away ---

    // { status: authorized | limited | denied, items: [{ id, video, duration?, thumb (file path) }] }, newest first.
    // Thumbnails are small JPEGs cached in tmp by asset id.
    @objc func recentPhotos(_ call: CAPPluginCall) {
        let limit = call.getInt("limit") ?? 90
        let side = CGFloat(call.getInt("size") ?? 300)
        PHPhotoLibrary.requestAuthorization(for: .readWrite) { status in
            guard status == .authorized || status == .limited else {
                call.resolve(["status": "denied", "items": [] as [Any]])
                return
            }
            DispatchQueue.global(qos: .userInitiated).async {
                let opts = PHFetchOptions()
                opts.sortDescriptors = [NSSortDescriptor(key: "creationDate", ascending: false)]
                opts.fetchLimit = limit
                opts.predicate = NSPredicate(format: "mediaType == %d || mediaType == %d",
                                             PHAssetMediaType.image.rawValue, PHAssetMediaType.video.rawValue)
                let assets = PHAsset.fetchAssets(with: opts)
                let dir = FileManager.default.temporaryDirectory.appendingPathComponent("InboxThumbs", isDirectory: true)
                try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
                let ro = PHImageRequestOptions()
                ro.isSynchronous = true
                ro.deliveryMode = .highQualityFormat
                ro.resizeMode = .fast
                ro.isNetworkAccessAllowed = true
                var items: [[String: Any]] = []
                assets.enumerateObjects { asset, _, _ in
                    let stamp = Int(asset.modificationDate?.timeIntervalSince1970 ?? 0)
                    let safe = asset.localIdentifier.replacingOccurrences(of: "/", with: "_")
                    let url = dir.appendingPathComponent("\(safe)-\(stamp)-\(Int(side)).jpg")
                    if !FileManager.default.fileExists(atPath: url.path) {
                        PHImageManager.default().requestImage(for: asset, targetSize: CGSize(width: side, height: side),
                                                              contentMode: .aspectFill, options: ro) { img, _ in
                            if let data = img?.jpegData(compressionQuality: 0.75) { try? data.write(to: url) }
                        }
                    }
                    var it: [String: Any] = ["id": asset.localIdentifier, "video": asset.mediaType == .video, "thumb": url.path]
                    if asset.mediaType == .video { it["duration"] = asset.duration }
                    items.append(it)
                }
                call.resolve(["status": status == .limited ? "limited" : "authorized", "items": items])
            }
        }
    }

    // The picked photos/videos as files (originals, edits included): { files: [{ path, name, type }] }
    @objc func exportAssets(_ call: CAPPluginCall) {
        let ids = call.getArray("ids", String.self) ?? []
        DispatchQueue.global(qos: .userInitiated).async {
            let fetched = PHAsset.fetchAssets(withLocalIdentifiers: ids, options: nil)
            var byId: [String: PHAsset] = [:]
            fetched.enumerateObjects { a, _, _ in byId[a.localIdentifier] = a }
            let dir = FileManager.default.temporaryDirectory.appendingPathComponent("InboxPicked", isDirectory: true)
            try? FileManager.default.removeItem(at: dir)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            var files: [[String: Any]] = []
            for id in ids {
                guard let asset = byId[id] else { continue }
                let resources = PHAssetResource.assetResources(for: asset)
                let wanted: [PHAssetResourceType] = asset.mediaType == .video ? [.fullSizeVideo, .video] : [.fullSizePhoto, .photo]
                var res: PHAssetResource? = nil
                for t in wanted where res == nil { res = resources.first { $0.type == t } }
                guard let r = res ?? resources.first else { continue }
                let original = resources.first { $0.type == .photo || $0.type == .video }?.originalFilename ?? r.originalFilename
                let ext = (r.originalFilename as NSString).pathExtension
                let base = (original as NSString).deletingPathExtension
                let name = ext.isEmpty ? original : "\(base).\(ext)"
                let url = dir.appendingPathComponent("\(UUID().uuidString)-\(name)")
                let o = PHAssetResourceRequestOptions()
                o.isNetworkAccessAllowed = true
                let done = DispatchSemaphore(value: 0)
                var ok = false
                PHAssetResourceManager.default().writeData(for: r, toFile: url, options: o) { err in
                    ok = err == nil
                    done.signal()
                }
                done.wait()
                guard ok else { continue }
                let mime = UTType(r.uniformTypeIdentifier)?.preferredMIMEType ?? (asset.mediaType == .video ? "video/quicktime" : "image/jpeg")
                files.append(["path": url.path, "name": name, "type": mime])
            }
            call.resolve(["files": files])
        }
    }

    // "Inbox sees only some photos": Apple's sheet to pick more
    @objc func manageLimitedPhotos(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            if let vc = self.bridge?.viewController { PHPhotoLibrary.shared().presentLimitedLibraryPicker(from: vc) }
            call.resolve()
        }
    }

    @objc func openSettings(_ call: CAPPluginCall) {
        DispatchQueue.main.async {
            if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
            call.resolve()
        }
    }
}
