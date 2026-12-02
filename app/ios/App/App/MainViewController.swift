import UIKit
import Capacitor

// The app's web view, plus Inbox's own native plugin (sharing in from other apps, and
// telling iOS who you message so they show up in the share sheet).
class MainViewController: CAPBridgeViewController {
    override open func capacitorDidLoad() {
        bridge?.registerPluginInstance(InboxSharePlugin())
        // On a Mac, macOS draws iPad apps at 77 %: scale the page back up so text is the normal Mac size.
        if ProcessInfo.processInfo.isiOSAppOnMac {
            webView?.pageZoom = 1.3
        }
        // Capacitor has just made itself the notification handler: put the reply handler in front of it.
        DispatchQueue.main.async { NotificationActions.install() }
    }
}
