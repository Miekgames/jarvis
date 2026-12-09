import UIKit

/// First launch (or "Change address"): where is your JARVIS? Checked before it's kept.
final class AddressViewController: UIViewController, UITextFieldDelegate {
    var onConnected: ((URL) -> Void)?

    private let field = UITextField()
    private let button = UIButton(type: .system)
    private let status = UILabel()
    private let spinner = UIActivityIndicatorView(style: .medium)

    override var preferredStatusBarStyle: UIStatusBarStyle { .lightContent }

    override func viewDidLoad() {
        super.viewDidLoad()
        view.backgroundColor = UIColor(red: 0.01, green: 0.03, blue: 0.05, alpha: 1)
        let cyan = UIColor(red: 0.62, green: 0.85, blue: 1, alpha: 1)

        let title = UILabel()
        title.text = "JARVIS"
        title.font = .monospacedSystemFont(ofSize: 30, weight: .semibold)
        title.textColor = cyan
        title.textAlignment = .center

        let about = UILabel()
        about.text = "Type the address of your JARVIS. Over Tailscale that's your PC's Tailscale address and "
            + "port, for example 100.64.0.10:8000. It stays on this phone."
        about.numberOfLines = 0
        about.font = .preferredFont(forTextStyle: .subheadline)
        about.textColor = UIColor(white: 0.75, alpha: 1)
        about.textAlignment = .center

        field.placeholder = "100.64.0.10:8000"
        field.text = Settings.address?.absoluteString
        field.keyboardType = .URL
        field.autocapitalizationType = .none
        field.autocorrectionType = .no
        field.spellCheckingType = .no
        field.returnKeyType = .go
        field.clearButtonMode = .whileEditing
        field.textColor = .white
        field.tintColor = cyan
        field.backgroundColor = UIColor(white: 1, alpha: 0.08)
        field.layer.cornerRadius = 10
        field.leftView = UIView(frame: CGRect(x: 0, y: 0, width: 12, height: 1))
        field.leftViewMode = .always
        field.attributedPlaceholder = NSAttributedString(string: "100.64.0.10:8000",
                                                         attributes: [.foregroundColor: UIColor(white: 1, alpha: 0.35)])
        field.delegate = self
        field.heightAnchor.constraint(equalToConstant: 48).isActive = true

        button.setTitle("Connect", for: .normal)
        button.titleLabel?.font = .preferredFont(forTextStyle: .headline)
        button.tintColor = cyan
        button.addTarget(self, action: #selector(connect), for: .touchUpInside)

        status.numberOfLines = 0
        status.font = .preferredFont(forTextStyle: .footnote)
        status.textColor = UIColor(red: 1, green: 0.55, blue: 0.5, alpha: 1)
        status.textAlignment = .center

        spinner.color = cyan
        spinner.hidesWhenStopped = true

        let stack = UIStackView(arrangedSubviews: [title, about, field, button, spinner, status])
        stack.axis = .vertical
        stack.spacing = 18
        stack.translatesAutoresizingMaskIntoConstraints = false
        view.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: view.layoutMarginsGuide.leadingAnchor, constant: 12),
            stack.trailingAnchor.constraint(equalTo: view.layoutMarginsGuide.trailingAnchor, constant: -12),
            stack.centerYAnchor.constraint(equalTo: view.safeAreaLayoutGuide.centerYAnchor, constant: -40),
        ])
    }

    override func viewDidAppear(_ animated: Bool) {
        super.viewDidAppear(animated)
        field.becomeFirstResponder()
    }

    func textFieldShouldReturn(_ textField: UITextField) -> Bool {
        connect()
        return true
    }

    @objc private func connect() {
        guard let address = Settings.normalise(field.text ?? "") else {
            status.text = "That doesn't look like an address. Try something like 100.64.0.10:8000."
            return
        }
        status.text = ""
        button.isEnabled = false
        spinner.startAnimating()
        var request = URLRequest(url: address.appendingPathComponent("api/health"))
        request.timeoutInterval = 8
        URLSession.shared.dataTask(with: request) { [weak self] _, response, error in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.spinner.stopAnimating()
                self.button.isEnabled = true
                if let http = response as? HTTPURLResponse, http.statusCode == 200 {
                    Settings.address = address
                    self.view.endEditing(true)
                    self.onConnected?(address)
                } else if let error = error {
                    self.status.text = "Couldn't reach JARVIS at \(address.absoluteString): \(error.localizedDescription) "
                        + "Is Tailscale on on this phone, and is JARVIS running on the PC?"
                } else {
                    self.status.text = "Something answered at \(address.absoluteString), but it isn't JARVIS."
                }
            }
        }.resume()
    }
}
