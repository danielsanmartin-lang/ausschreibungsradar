// El envoltorio nativo: una ventana de macOS con la bandeja dentro.
//
// Lo que arregla es el arranque. Hasta ahora había que hacer doble clic en
// `start.command`, que deja una ventana de Terminal abierta —y quien la cierra por
// costumbre se lleva el servidor por delante— y la aplicación en una pestaña del
// navegador, entre las otras treinta. Esto es un icono en el Dock.
//
// Deliberadamente NO reimplementa nada. Toda la lógica sigue en Python y la interfaz
// sigue siendo `web/`: esto arranca `radar.py serve`, espera a que conteste y lo enseña
// en un WKWebView. El día que haya que cambiar la bandeja se cambia el HTML, como
// antes, sin recompilar nada.
//
// Se compila con las Command Line Tools, sin Xcode:
//
//     python3 herramientas/construir_app.py
//
// Dos cosas que parecen detalles y no lo son, explicadas donde ocurren: el menú
// «Edición» hay que construirlo a mano o no funcionan ⌘C y ⌘V dentro de la web, y al
// salir hay que matar el servidor pero NO la ingesta.
//
// Desde la 2.4, además, cerrar la ventana no cierra la aplicación —se queda en el Dock,
// como Slack o Mail— porque el servidor busca solo cada pocas horas y esta ventana es la
// que pone el aviso de macOS cuando llega algo (ver «Avisos»). ⌘Q sí lo para todo.

import AppKit
import UniformTypeIdentifiers
import UserNotifications
import WebKit

// MARK: - Registro

/// Traza a stderr. Invisible al hacer doble clic, legible al arrancar el binario a mano:
///
///     "Ausschreibungsradar.app/Contents/MacOS/ausschreibungsradar"
///
/// Existe porque la primera versión se quedaba en «Arrancando el radar…» sin decir por
/// qué, y desde fuera no había manera de saber si el problema era Python, la carpeta o
/// el puerto.
func traza(_ mensaje: String) {
    FileHandle.standardError.write(Data("[radar] \(mensaje)\n".utf8))
}

// MARK: - Configuración

enum Ajustes {
    static let puerto = 8812
    static let host = "127.0.0.1"
    static var base: URL { URL(string: "http://\(host):\(puerto)/")! }

    /// La última carpeta en la que se guardó una exportación (Excel, CSV o PDF). La
    /// próxima vez el diálogo de guardar se abre ahí; la primera, en Descargas.
    static let claveCarpetaExportar = "carpetaExportar"

    static func carpetaExportar() -> URL {
        if let ruta = UserDefaults.standard.string(forKey: claveCarpetaExportar) {
            var esCarpeta: ObjCBool = false
            if FileManager.default.fileExists(atPath: ruta, isDirectory: &esCarpeta),
               esCarpeta.boolValue {
                return URL(fileURLWithPath: ruta, isDirectory: true)
            }
        }
        return FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Downloads")
    }

    static func recordarCarpeta(de fichero: URL) {
        UserDefaults.standard.set(fichero.deletingLastPathComponent().path,
                                  forKey: claveCarpetaExportar)
    }

    /// Donde está el programa: la carpeta que tiene `radar.py`.
    ///
    /// Se mira en dos sitios, y el orden importa:
    ///
    /// 1. **`Contents/Resources` del propio bundle.** Es el caso normal: el `.app` se
    ///    lleva el código dentro, así que es un único fichero que se arrastra a
    ///    Aplicaciones y se manda por correo. Los datos no van ahí —dentro de un bundle
    ///    no se escribe— y de eso se encarga `radar/rutas.py`, que al verse dentro de
    ///    un `.app` manda la base y los perfiles a `~/Library/Application Support`.
    /// 2. **Al lado del bundle.** Es el caso de quien trabaja en el proyecto: se compila
    ///    la app en la carpeta del repositorio y se quiere que use ESE código y ESA
    ///    base, no una copia congelada dentro del bundle. Sin esto, cada cambio en el
    ///    Python obligaría a volver a montar la app para verlo.
    /// 3. **La copia de trabajo recordada.** Cada vez que arranca desde el repositorio,
    ///    la app apunta esa carpeta en sus preferencias. Si luego se arrastra a
    ///    Aplicaciones, o se abre otra copia de la app en este mismo Mac, sigue usando
    ///    ese repositorio y su base en lugar de estrenar una vacía en Application
    ///    Support y ponerse a descargar el histórico. A un compañero no le afecta: su
    ///    app nunca ha arrancado desde un repositorio y no tiene nada apuntado. Para
    ///    probar aquí la experiencia de un compañero:
    ///    `defaults delete app.zepo.ausschreibungsradar carpetaProyecto`.
    static let claveProyecto = "carpetaProyecto"

    static func raizProyecto() -> URL? {
        let fm = FileManager.default
        let tiene = { (u: URL) in
            fm.fileExists(atPath: u.appendingPathComponent("radar.py").path)
        }

        // Una copia de trabajo manda sobre la copia empaquetada: si el .app está dentro
        // del repositorio, se desarrolla contra el repositorio.
        var candidata = Bundle.main.bundleURL.deletingLastPathComponent()
        for _ in 0..<5 {
            if tiene(candidata) {
                UserDefaults.standard.set(candidata.path, forKey: claveProyecto)
                return candidata
            }
            candidata = candidata.deletingLastPathComponent()
        }

        // Fuera del repositorio, el que se usó la última vez, si sigue ahí.
        if let ruta = UserDefaults.standard.string(forKey: claveProyecto) {
            let recordada = URL(fileURLWithPath: ruta, isDirectory: true)
            if tiene(recordada) {
                traza("außerhalb des Repositorys; verwende das gemerkte")
                return recordada
            }
        }

        if let recursos = Bundle.main.resourceURL, tiene(recursos) { return recursos }
        return nil
    }
}

/// La versión que dice el código Python, leyendo la línea de `radar/__init__.py`.
///
/// Es la misma técnica que usa `actualizacion._version_del_arbol()`, y por el mismo
/// motivo: para saber un número no hay que ejecutar nada.
func versionDelProyecto() -> String? {
    guard let raiz = Ajustes.raizProyecto(),
          let texto = try? String(contentsOf: raiz.appendingPathComponent("radar/__init__.py"),
                                  encoding: .utf8)
    else { return nil }
    for linea in texto.split(separator: "\n") where linea.hasPrefix("__version__") {
        return linea.split(separator: "=", maxSplits: 1).last?
            .trimmingCharacters(in: CharacterSet(charactersIn: " \"'\t\r"))
    }
    return nil
}

/// La versión de este bundle.
func versionDelBundle() -> String {
    Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "?"
}

// MARK: - Localizar Python

enum Python {
    /// Dónde buscar, en orden. Homebrew primero porque en un Mac de desarrollo es el
    /// que está actualizado.
    static let candidatos = [
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        "/usr/bin/python3",
    ]

    /// El primer Python 3.9+ que de verdad arranque.
    ///
    /// No basta con que el fichero exista, y esto es exactamente lo que documenta
    /// `start.command`: macOS trae en `/usr/bin/python3` un lanzador que está ahí
    /// aunque Python no lo esté, y al invocarlo abre el instalador de las herramientas
    /// de Xcode y falla. Así que se comprueba ejecutándolo.
    static func localizar() -> String? {
        var aProbar = candidatos
        // Y lo que diga el PATH del usuario, por si tiene pyenv o un conda.
        if let delPath = conWhich() { aProbar.insert(delPath, at: 0) }

        for ruta in aProbar where FileManager.default.isExecutableFile(atPath: ruta) {
            if valeLaVersion(ruta) { return ruta }
        }
        return nil
    }

    private static func conWhich() -> String? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/which")
        p.arguments = ["python3"]
        let salida = Pipe()
        p.standardOutput = salida
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return nil }

        // Se VACÍA la tubería antes de esperar, no después. Al revés es el bloqueo
        // clásico: si el hijo escribe más de lo que cabe en el búfer de la tubería
        // (unos 64 KB) se queda parado esperando que alguien lea, el padre se queda
        // parado en `waitUntilExit()` esperando que el hijo acabe, y la aplicación no
        // llega nunca a abrir la ventana. Con `which python3` no pasa —son cuarenta
        // bytes— pero es una trampa que no cuesta nada desarmar, y el arranque es
        // justo el sitio donde un bloqueo no se puede ni diagnosticar.
        let datos = salida.fileHandleForReading.readDataToEndOfFile()
        p.waitUntilExit()

        guard p.terminationStatus == 0 else { return nil }
        let texto = String(decoding: datos, as: UTF8.self)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return texto.isEmpty ? nil : texto
    }

    private static func valeLaVersion(_ ruta: String) -> Bool {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: ruta)
        p.arguments = ["-c", "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch { return false }
        p.waitUntilExit()
        return p.terminationStatus == 0
    }
}

// MARK: - El servidor

/// Arranca `radar.py serve` y lo para al salir.
final class Servidor {
    private var proceso: Process?
    /// Cierto cuando el servidor ya estaba en marcha antes de abrir la app: entonces no
    /// es nuestro y no se para al salir. Pasa al abrir la app teniendo ya un
    /// `start.command` corriendo, y matarle el servidor a otro proceso sería grosero.
    private(set) var ajeno = false

    /// ¿Contesta ya algo en el puerto?
    ///
    /// Se pregunta por `/api/resumen` y no solo por que el socket acepte conexiones:
    /// el `ThreadingHTTPServer` acepta desde el primer momento, pero la primera
    /// consulta contra una base de 3,3 GB tarda lo suyo, y cargar la página antes de
    /// que la API conteste enseña una bandeja vacía que luego se rellena de golpe.
    static func responde(timeout: TimeInterval = 1.5) -> Bool {
        var url = URLComponents(string: "http://\(Ajustes.host):\(Ajustes.puerto)/api/resumen")!
        url.queryItems = nil
        var peticion = URLRequest(url: url.url!)
        peticion.timeoutInterval = timeout
        peticion.cachePolicy = .reloadIgnoringLocalCacheData

        let espera = DispatchSemaphore(value: 0)
        var ok = false
        let tarea = URLSession.shared.dataTask(with: peticion) { _, respuesta, _ in
            ok = (respuesta as? HTTPURLResponse)?.statusCode == 200
            espera.signal()
        }
        tarea.resume()
        _ = espera.wait(timeout: .now() + timeout + 0.5)
        return ok
    }

    enum Fallo: Error, LocalizedError {
        case sinPython
        case sinProyecto
        case noArranca(String)

        var errorDescription: String? {
            switch self {
            case .sinPython:
                return """
                Kein Python 3.9 oder neuer gefunden, und ohne das startet hier nichts.

                macOS bringt es nicht mehr mit: Apple hat Python mit Catalina aus dem \
                System entfernt. Auf einem neuen Mac installierst du es deshalb einmal von \
                python.org/downloads/macos. Mit Homebrew: brew install python3
                """
            case .sinProyecto:
                return """
                Diese Kopie der App ist unvollständig: Das Programm fehlt darin.

                Baue sie mit „python3 herramientas/construir_app.py“ neu, oder lass dir \
                eine neue Kopie geben.
                """
            case .noArranca(let motivo):
                return "Der Server hat nicht geantwortet.\n\n\(motivo)"
            }
        }
    }

    func arrancar() throws {
        traza("prüfe, ob auf Port \(Ajustes.puerto) schon ein Server läuft …")
        if Servidor.responde() {
            traza("ja: wird wiederverwendet")
            // Ya hay uno. Se reutiliza en lugar de fallar por el puerto ocupado: es lo
            // que hace que abrir la app dos veces no monte dos servidores.
            ajeno = true
            return
        }
        guard let raiz = Ajustes.raizProyecto() else {
            traza("radar.py ist weder im Bundle noch daneben zu finden "
                  + "(\(Bundle.main.bundleURL.path))")
            throw Fallo.sinProyecto
        }
        traza("Projekt in \(raiz.path)")
        guard let python = Python.localizar() else {
            traza("kein brauchbares Python 3.9+")
            throw Fallo.sinPython
        }
        traza("Python in \(python)")

        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        // `-B`: que Python no escriba `__pycache__`. No es una optimización, es una
        // condición: el código vive dentro del .app, y escribir ahí invalida la firma
        // —medido: 17 ficheros añadidos y `codesign --verify` en rojo tras el primer
        // arranque— además de no poder hacerse si la app está en /Applications, que no
        // es del usuario.
        p.arguments = ["-B", "-u", "radar.py", "serve",
                       "--sin-navegador", "--puerto", String(Ajustes.puerto)]
        p.currentDirectoryURL = raiz

        // Y lo mismo por entorno, porque la ingesta la lanza `radar/busqueda.py` como
        // otro proceso con `sys.executable` y sin `-B`: la variable sí la hereda, el
        // argumento no. Se parte del entorno heredado en lugar de fijar uno nuevo para
        // no dejar al hijo sin PATH ni HOME.
        var entorno = ProcessInfo.processInfo.environment
        entorno["PYTHONDONTWRITEBYTECODE"] = "1"
        p.environment = entorno
        // La salida del servidor no se lee: lo que importa lo cuenta la propia bandeja,
        // y un Pipe que nadie vacía acaba bloqueando al hijo cuando llena el búfer.
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do { try p.run() } catch {
            traza("Start fehlgeschlagen: \(error.localizedDescription)")
            throw Fallo.noArranca(error.localizedDescription)
        }
        proceso = p
        traza("Server gestartet (PID \(p.processIdentifier))")
    }

    /// Espera a que conteste, sondeando. Devuelve en el hilo principal.
    func esperar(hasta segundos: Int = 90, listo: @escaping (Result<Void, Error>) -> Void) {
        DispatchQueue.global(qos: .userInitiated).async { [weak self] in
            for _ in 0..<segundos {
                if Servidor.responde() {
                    DispatchQueue.main.async { listo(.success(())) }
                    return
                }
                // Si el proceso se ha muerto, no tiene sentido seguir esperando 90 s.
                if let p = self?.proceso, !p.isRunning {
                    let codigo = p.terminationStatus
                    DispatchQueue.main.async {
                        listo(.failure(Fallo.noArranca(
                            "Der Python-Prozess wurde mit Code \(codigo) beendet. "
                            + "Starte ihn im Terminal mit „python3 radar.py serve“, "
                            + "um zu sehen, was er meldet.")))
                    }
                    return
                }
                Thread.sleep(forTimeInterval: 1)
            }
            DispatchQueue.main.async {
                listo(.failure(Fallo.noArranca("Nach \(segundos) Sekunden kam noch keine Antwort.")))
            }
        }
    }

    /// El PID del servidor si es nuestro, o 0. Lo necesita el script que vuelve a abrir
    /// la app: tiene que esperar a que este servidor suelte el puerto, o la app nueva lo
    /// encontraría todavía contestando, lo daría por «ajeno» y se quedaría sin servidor
    /// en cuanto terminara de morirse.
    var pidPropio: Int32 {
        guard !ajeno, let p = proceso, p.isRunning else { return 0 }
        return p.processIdentifier
    }

    /// Para el servidor. NO toca la ingesta.
    ///
    /// `radar/busqueda.py` lanza la descarga como un proceso aparte y desligado, a
    /// propósito: dura horas y tiene que sobrevivir al cierre de la terminal. Aquí solo
    /// se termina el hijo que hemos arrancado nosotros —el servidor—, así que una carga
    /// en marcha sigue bajando datos después de cerrar la ventana, que es justo lo que
    /// promete el mensaje de `start.command`.
    func parar() {
        guard !ajeno, let p = proceso, p.isRunning else { return }
        p.terminate()
        // Un margen corto para que cierre el socket y suelte la base; si no se va,
        // se le deja, porque colgar el cierre de la app es peor.
        for _ in 0..<20 where p.isRunning { Thread.sleep(forTimeInterval: 0.05) }
    }
}

// MARK: - La franja de arriba

/// Por dónde se arrastra la ventana. Con la barra de título integrada, como en Zepo Desk,
/// la web llega hasta arriba del todo, y un WKWebView se queda todos los clics que caen
/// encima: sin esta vista la ventana no se podría mover. Va por encima de la web y ocupa
/// la misma franja que la web deja libre (`--franja` en `styles.css`), así que no tapa
/// nada que se pueda pulsar. El doble clic hace lo que diga Ajustes del Sistema —ampliar,
/// minimizar o nada—, igual que en cualquier barra de título.
final class ZonaArrastre: NSView {
    override var mouseDownCanMoveWindow: Bool { true }

    override func mouseDown(with event: NSEvent) {
        guard let ventana = window else { return }
        if event.clickCount == 2 {
            switch UserDefaults.standard.string(forKey: "AppleActionOnDoubleClick") {
            case "Minimize": ventana.performMiniaturize(nil)
            case "None": break
            default: ventana.performZoom(nil)
            }
            return
        }
        ventana.performDrag(with: event)
    }
}

// MARK: - La aplicación

final class Delegado: NSObject, NSApplicationDelegate, WKNavigationDelegate,
                      WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler,
                      UNUserNotificationCenterDelegate {
    private let servidor = Servidor()
    private var ventana: NSWindow!
    private var web: WKWebView!
    private var aviso: NSTextField!
    /// Pregunta al servidor cada minuto si hay algo que avisar (ver «Avisos»).
    private var relojAvisos: Timer?
    /// Que App Nap no duerma el reloj de los avisos con la ventana cerrada.
    private var actividad: NSObjectProtocol?

    // MARK: Ciclo de vida

    func applicationDidFinishLaunching(_ notification: Notification) {
        construirMenu()
        construirVentana()

        // Primero lo propio: si el código ya es de una versión más nueva que esta
        // ventana, se rehace y se vuelve a abrir antes de arrancar nada. Lo de preguntar
        // a GitHub por versiones nuevas lo hace después la pantalla de arranque de la web.
        if ponerAlDiaLaVentana() { return }
        arrancarServidor()
    }

    private func arrancarServidor() {
        do {
            try servidor.arrancar()
        } catch {
            mostrarFalloYSalir(error)
            return
        }

        aviso.isHidden = false
        aviso.stringValue = servidor.ajeno
            ? "Verbindung zum bereits laufenden Radar …"
            : "Radar wird gestartet …"

        servidor.esperar { [weak self] resultado in
            guard let self else { return }
            switch resultado {
            case .success:
                self.aviso.isHidden = true
                self.web.isHidden = false
                self.web.load(URLRequest(url: Ajustes.base))
                self.empezarAvisos()
            case .failure(let error):
                self.mostrarFalloYSalir(error)
            }
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        relojAvisos?.invalidate()
        if let actividad { ProcessInfo.processInfo.endActivity(actividad) }
        servidor.parar()
    }

    /// Cerrar la ventana NO cierra la aplicación, como en Slack o en Mail. Hasta la 2.3
    /// sí: era una app de una sola ventana y dejarla viva dejaba el servidor corriendo
    /// sin que se viera. Ahora ese servidor busca solo cada pocas horas y esta ventana es
    /// la que avisa de lo que llega, así que tiene que seguir viva con la ventana
    /// cerrada. Se ve igual que cualquier otra: el punto bajo el icono del Dock. ⌘Q la
    /// cierra de verdad y para el servidor (`applicationWillTerminate`).
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        false
    }

    /// Un clic en el icono del Dock con la ventana cerrada la vuelve a abrir.
    func applicationShouldHandleReopen(_ sender: NSApplication,
                                       hasVisibleWindows flag: Bool) -> Bool {
        if !flag { mostrarVentana() }
        return true
    }

    private func mostrarVentana() {
        if ventana.isMiniaturized { ventana.deminiaturize(nil) }
        ventana.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // MARK: Ventana

    private func construirVentana() {
        ventana = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1280, height: 860),
            styleMask: [.titled, .closable, .resizable, .miniaturizable, .fullSizeContentView],
            backing: .buffered, defer: false)
        // El título se queda para el menú Ventana y Mission Control, pero no se pinta: la
        // barra de título va integrada, como en Zepo Desk, y la barra lateral de la web sube
        // hasta los botones de cerrar y minimizar.
        ventana.title = "Ausschreibungsradar"
        ventana.titleVisibility = .hidden
        ventana.titlebarAppearsTransparent = true
        // Una barra de herramientas vacía y unificada no es para poner nada en ella: es lo
        // que baja los botones de la ventana al centro de una franja de 52 px, a la altura
        // del logo de la barra lateral. Sin ella quedan pegados al borde de arriba.
        ventana.toolbar = NSToolbar(identifier: "radar")
        ventana.toolbarStyle = .unified
        // Por debajo de esto la bandeja empieza a apilar los filtros en cuatro líneas.
        ventana.minSize = NSSize(width: 820, height: 560)
        // Recuerda tamaño y posición sin que haya que guardar preferencias a mano.
        ventana.setFrameAutosaveName("ventana-radar")
        // Al cerrarla solo se esconde: la aplicación sigue en el Dock y la reabre igual
        // que estaba, con la misma página cargada (ver `applicationShouldHandleReopen`).
        ventana.isReleasedWhenClosed = false

        let configuracion = WKWebViewConfiguration()
        // El servidor manda `Cache-Control: no-store`, pero un almacén persistente
        // igualmente guardaría el localStorage de la bandeja —el orden elegido, los
        // avisos descartados— que es justo lo que se quiere conservar entre arranques.
        configuracion.websiteDataStore = .default()
        // El puente con la pantalla de arranque: cuando instala una versión nueva, es la
        // web la que sabe que ha terminado y la ventana la única que puede cerrarse y
        // volver a abrirse. `window.webkit.messageHandlers.radar.postMessage(…)`.
        configuracion.userContentController.add(self, name: "radar")
        // Lo que sabe hacer esta ventana, para que la web no le pida lo que no sabe. Una
        // ventana vieja con código nuevo —la copia de Aplicaciones que usa el repositorio
        // antes de ponerse al día— recibía «pdf» y no hacía nada, sin decir por qué.
        let capacidades = ["pdf", "avisos", "guardar-como", "atras"]
            .map { "'\($0)'" }.joined(separator: ", ")
        configuracion.userContentController.addUserScript(WKUserScript(
            source: "window.radarVentana = { version: '\(versionDelBundle())', puede: [\(capacidades)] };",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))

        // Sin esto, el PDF sale sin las barras de los gráficos: son fondos de color, y al
        // imprimir WebKit los quita para ahorrar tinta.
        if #available(macOS 13.3, *) {
            configuracion.preferences.shouldPrintBackgrounds = true
        }

        web = WKWebView(frame: ventana.contentView!.bounds, configuration: configuracion)
        web.autoresizingMask = [.width, .height]
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = false
        // El inspector web, para poder mirar la consola cuando algo no pinta. Es una
        // herramienta interna; no hay motivo para esconderlo.
        if web.responds(to: Selector(("setInspectable:"))) {
            web.setValue(true, forKey: "inspectable")
        }
        web.isHidden = true

        aviso = NSTextField(labelWithString: "")
        aviso.alignment = .center
        aviso.font = .systemFont(ofSize: 13)
        aviso.textColor = .secondaryLabelColor
        aviso.translatesAutoresizingMaskIntoConstraints = false

        let arrastre = ZonaArrastre()
        arrastre.translatesAutoresizingMaskIntoConstraints = false

        let contenedor = NSView(frame: ventana.contentView!.bounds)
        contenedor.addSubview(web)
        contenedor.addSubview(aviso)
        // La última, para quedar por encima de la web.
        contenedor.addSubview(arrastre)
        NSLayoutConstraint.activate([
            aviso.centerXAnchor.constraint(equalTo: contenedor.centerXAnchor),
            aviso.centerYAnchor.constraint(equalTo: contenedor.centerYAnchor),
            arrastre.topAnchor.constraint(equalTo: contenedor.topAnchor),
            arrastre.leadingAnchor.constraint(equalTo: contenedor.leadingAnchor),
            arrastre.trailingAnchor.constraint(equalTo: contenedor.trailingAnchor),
            // La misma altura que `--franja` en `styles.css`: si cambia una, la otra.
            arrastre.heightAnchor.constraint(equalToConstant: 52),
        ])
        ventana.contentView = contenedor

        ventana.center()
        ventana.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func mostrarFalloYSalir(_ error: Error) {
        aviso.isHidden = false
        web.isHidden = true
        aviso.stringValue = error.localizedDescription

        let alerta = NSAlert()
        alerta.alertStyle = .critical
        alerta.messageText = "Ausschreibungsradar konnte nicht geöffnet werden"
        alerta.informativeText = error.localizedDescription
        alerta.addButton(withTitle: "Schließen")
        alerta.beginSheetModal(for: ventana) { _ in NSApp.terminate(nil) }
    }

    // MARK: Menú
    //
    // Entero a mano, porque un binario de `swiftc` no tiene nib y `NSApp.mainMenu`
    // empieza vacío.
    //
    // El menú «Edición» NO es decorativo y es el que más fácil se olvida: los atajos de
    // cortar, copiar, pegar y seleccionar todo dentro de un WKWebView los sirve el
    // *first responder* a través de estos items. Sin el menú, ⌘C y ⌘V no hacen nada en
    // la caja de búsqueda ni en el área de notas de la ficha, y la app parece rota sin
    // que haya ningún error en ninguna parte.

    private func construirMenu() {
        let principal = NSMenu()

        let nombre = "Ausschreibungsradar"
        let mApp = NSMenuItem()
        let app = NSMenu()
        app.addItem(withTitle: "Über \(nombre)",
                    action: #selector(acercaDe), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: "Jetzt nach Neuem suchen",
                    action: #selector(buscarAhora), keyEquivalent: "r")
            .keyEquivalentModifierMask = [.command, .shift]
        app.addItem(.separator())
        app.addItem(withTitle: "\(nombre) ausblenden",
                    action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        app.addItem(withTitle: "Andere ausblenden",
                    action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
            .keyEquivalentModifierMask = [.command, .option]
        app.addItem(.separator())
        app.addItem(withTitle: "\(nombre) beenden",
                    action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        mApp.submenu = app
        principal.addItem(mApp)

        let mEdicion = NSMenuItem()
        let edicion = NSMenu(title: "Bearbeiten")
        edicion.addItem(withTitle: "Widerrufen", action: Selector(("undo:")), keyEquivalent: "z")
        edicion.addItem(withTitle: "Wiederholen", action: Selector(("redo:")), keyEquivalent: "Z")
        edicion.addItem(.separator())
        edicion.addItem(withTitle: "Ausschneiden", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edicion.addItem(withTitle: "Kopieren", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edicion.addItem(withTitle: "Einsetzen", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edicion.addItem(withTitle: "Alles auswählen",
                        action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        mEdicion.submenu = edicion
        principal.addItem(mEdicion)

        let mVer = NSMenuItem()
        let ver = NSMenu(title: "Darstellung")
        ver.addItem(withTitle: "Zurück", action: #selector(atras), keyEquivalent: "[")
        ver.addItem(withTitle: "Neu laden", action: #selector(recargar), keyEquivalent: "r")
        ver.addItem(.separator())
        ver.addItem(withTitle: "Schrift vergrößern", action: #selector(masTexto), keyEquivalent: "+")
        ver.addItem(withTitle: "Schrift verkleinern", action: #selector(menosTexto), keyEquivalent: "-")
        ver.addItem(withTitle: "Originalgröße", action: #selector(textoNormal), keyEquivalent: "0")
        ver.addItem(.separator())
        ver.addItem(withTitle: "Vollbildmodus",
                    action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
            .keyEquivalentModifierMask = [.command, .control]
        mVer.submenu = ver
        principal.addItem(mVer)

        let mVentana = NSMenuItem()
        let ventanaMenu = NSMenu(title: "Fenster")
        ventanaMenu.addItem(withTitle: "Im Dock ablegen",
                            action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        ventanaMenu.addItem(withTitle: "Zoomen",
                            action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        ventanaMenu.addItem(.separator())
        ventanaMenu.addItem(withTitle: "Schließen",
                            action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        mVentana.submenu = ventanaMenu
        principal.addItem(mVentana)
        NSApp.windowsMenu = ventanaMenu

        let mAyuda = NSMenuItem()
        let ayuda = NSMenu(title: "Hilfe")
        ayuda.addItem(withTitle: "README öffnen",
                      action: #selector(abrirReadme), keyEquivalent: "")
        ayuda.addItem(withTitle: "Programmordner anzeigen",
                      action: #selector(mostrarCarpeta), keyEquivalent: "")
        mAyuda.submenu = ayuda
        principal.addItem(mAyuda)
        NSApp.helpMenu = ayuda

        NSApp.mainMenu = principal
    }

    // MARK: Acciones del menú

    @objc private func acercaDe() {
        let version = versionDelBundle()
        let alerta = NSAlert()
        alerta.messageText = "Ausschreibungsradar \(version)"
        alerta.informativeText = """
        Öffentliche Ausschreibungen zu Security-Awareness und E-Mail-Sicherheit \
        von Bund, Ländern und Kommunen.

        Daten und Oberfläche liefert das Python-Programm selbst; dieses Fenster \
        startet es nur und zeigt es an.
        """
        alerta.addButton(withTitle: "Schließen")
        alerta.beginSheetModal(for: ventana, completionHandler: nil)
    }

    @objc private func recargar() { web.reload() }
    /// La pantalla anterior, como «‹» en la cabecera de la página: el historial lo lleva
    /// la web (`volverAtras` en `web/js/panel.js`).
    @objc private func atras() {
        web.evaluateJavaScript("window.volverAtras && window.volverAtras()")
    }
    @objc private func masTexto() { web.pageZoom = min(web.pageZoom + 0.1, 2.5) }
    @objc private func menosTexto() { web.pageZoom = max(web.pageZoom - 0.1, 0.6) }
    @objc private func textoNormal() { web.pageZoom = 1 }

    /// Pulsa el botón «Buscar ahora» de la bandeja en lugar de llamar a la API.
    ///
    /// Así hay un solo camino: el mismo que el del botón, con sus avisos, su barra de
    /// progreso y su comprobación de que no haya ya una carga en marcha. Duplicar la
    /// llamada aquí significaría mantener dos.
    @objc private func buscarAhora() {
        web.evaluateJavaScript("document.getElementById('buscar-ahora')?.click()")
    }

    /// El README, que en este repositorio es uno solo y está en alemán, como la app.
    @objc private func abrirReadme() {
        guard let raiz = Ajustes.raizProyecto() else { return }
        NSWorkspace.shared.open(raiz.appendingPathComponent("README.md"))
    }

    @objc private func mostrarCarpeta() {
        guard let raiz = Ajustes.raizProyecto() else { return }
        NSWorkspace.shared.selectFile(nil, inFileViewerRootedAtPath: raiz.path)
    }

    // MARK: Versiones
    //
    // La instalación en sí la hacen Python y la pantalla de arranque de la web, sin
    // preguntar: al abrir, si hay versión nueva, se instala. Aquí solo queda lo que no
    // puede hacer nadie más que la ventana, que es cerrarse y volver a abrirse —ya con
    // el .app rehecho o cambiado por el nuevo—. No hay menú ni diálogo de «Actualizar»:
    // una actualización que se puede dejar para luego se deja para siempre.

    /// Marca con la que se vuelve a abrir la app tras rehacerse o cambiarse. Evita un
    /// bucle si, por lo que sea, el .app rehecho sigue sin cuadrar con el código.
    static let marcaRelanzada = "--relanzada"

    /// ¿Esta ventana se puede rehacer desde el código que está usando?
    ///
    /// Solo en una copia de trabajo, y solo si el .app que corre es el que monta
    /// `construir_app.py` —el de la raíz del proyecto—: rehacer otro no cambiaría este.
    /// En la app empaquetada no hace falta nunca: su versión y la de su código son la
    /// misma por construcción, y la que se actualiza es la app entera.
    private func sePuedeRehacer() -> Bool {
        guard let raiz = Ajustes.raizProyecto(),
              raiz.standardizedFileURL != Bundle.main.resourceURL?.standardizedFileURL,
              FileManager.default.fileExists(
                atPath: raiz.appendingPathComponent("herramientas/construir_app.py").path)
        else { return false }
        let esperado = raiz.appendingPathComponent("Ausschreibungsradar.app")
        return esperado.standardizedFileURL.path == Bundle.main.bundleURL.standardizedFileURL.path
    }

    /// Si el código es más nuevo que esta ventana, se rehace y se vuelve a abrir sola.
    ///
    /// Pasa cuando la versión nueva se instaló con la ventana vieja —por la terminal,
    /// con `radar.py actualizar`, o con una ventana de antes de que esto existiera—.
    /// Antes se ofrecía con un «Rehacer ahora / Más tarde»; ahora no se pregunta. Si
    /// rehacerla falla, se sigue con la vieja, que funciona igual: el shell no depende
    /// de la versión de Python, solo la dice mal en «Acerca de».
    ///
    /// Devuelve `true` si se está rehaciendo; entonces no hay que arrancar nada más.
    private func ponerAlDiaLaVentana() -> Bool {
        let delBundle = versionDelBundle()
        guard let delProyecto = versionDelProyecto() else {
            traza("die Version in radar/__init__.py ist nicht lesbar")
            return false
        }
        traza("Version: Bundle \(delBundle) · Projekt \(delProyecto)")
        guard delProyecto != delBundle,
              !CommandLine.arguments.contains(Delegado.marcaRelanzada)
        else { return false }
        if !sePuedeRehacer() {
            return ponerAlDiaFueraDelRepositorio(version: delProyecto)
        }

        traza("das Bundle ist veraltet; es wird neu gebaut")
        aviso.isHidden = false
        aviso.stringValue = "Fenster wird auf Version \(delProyecto) aktualisiert …"
        rehacerApp { [weak self] ok, texto in
            guard let self else { return }
            if ok {
                self.relanzar()
            } else {
                traza("Neubau fehlgeschlagen: \(texto.suffix(400))")
                self.arrancarServidor()
            }
        }
        return true
    }

    /// La copia que está fuera del repositorio pero usa su código (la de Aplicaciones, ver
    /// `Ajustes.raizProyecto`) también se pone al día: se rehace la del repositorio y se
    /// pone en el sitio de esta. Hasta la 2.4.1 no se hacía, y la ventana se quedaba en la
    /// versión con la que se copió mientras el código avanzaba: en la 2.4.0, «Exportar
    /// PDF» no hacía nada porque la ventana de la 2.3.3 no sabía qué era.
    ///
    /// Si la carpeta de esta copia no deja escribir, no se intenta (se sigue con la
    /// vieja, que funciona salvo en lo nuevo). Y si el cambio falla, se apunta la versión
    /// para no rehacerla en cada arranque.
    private static let claveFalloPonerAlDia = "ponerAlDiaFallida"

    private func ponerAlDiaFueraDelRepositorio(version: String) -> Bool {
        let fm = FileManager.default
        guard let raiz = Ajustes.raizProyecto(),
              raiz.standardizedFileURL != Bundle.main.resourceURL?.standardizedFileURL,
              fm.fileExists(atPath: raiz.appendingPathComponent("herramientas/construir_app.py").path),
              fm.isWritableFile(atPath: Bundle.main.bundleURL.deletingLastPathComponent().path),
              UserDefaults.standard.string(forKey: Delegado.claveFalloPonerAlDia) != version
        else { return false }

        traza("Kopie außerhalb des Repositorys und veraltet; baue die im Repository neu und tausche sie aus")
        aviso.isHidden = false
        aviso.stringValue = "Fenster wird auf Version \(version) aktualisiert …"
        rehacerApp { [weak self] ok, texto in
            guard let self else { return }
            let hecha = raiz.appendingPathComponent("Ausschreibungsradar.app")
            let temporal = fm.temporaryDirectory
                .appendingPathComponent("radar-ventana-\(ProcessInfo.processInfo.processIdentifier)")
            let copia = temporal.appendingPathComponent("Ausschreibungsradar.app")
            do {
                guard ok else { throw NSError(domain: "radar", code: 1, userInfo: [
                    NSLocalizedDescriptionKey: String(texto.suffix(400))]) }
                try? fm.removeItem(at: temporal)
                try fm.createDirectory(at: temporal, withIntermediateDirectories: true)
                // Una copia y no la del repositorio: el cambio la mueve a su sitio, y la del
                // repositorio tiene que quedarse donde está.
                try fm.copyItem(at: hecha, to: copia)
            } catch {
                traza("Aktualisierung fehlgeschlagen: \(error.localizedDescription)")
                UserDefaults.standard.set(version, forKey: Delegado.claveFalloPonerAlDia)
                self.arrancarServidor()
                return
            }
            UserDefaults.standard.removeObject(forKey: Delegado.claveFalloPonerAlDia)
            self.relanzar(sustituyendoPor: copia, version: version,
                          fallo: temporal.appendingPathComponent("fallo.txt"))
        }
        return true
    }

    /// `construir_app.py --forzar` en segundo plano. Vuelve en el hilo principal.
    private func rehacerApp(listo: @escaping (Bool, String) -> Void) {
        guard let raiz = Ajustes.raizProyecto(), let python = Python.localizar() else {
            listo(false, "Projekt oder Python nicht gefunden")
            return
        }
        DispatchQueue.global(qos: .userInitiated).async {
            let p = Process()
            p.executableURL = URL(fileURLWithPath: python)
            p.arguments = ["herramientas/construir_app.py", "--forzar"]
            p.currentDirectoryURL = raiz
            let salida = Pipe()
            p.standardOutput = salida
            p.standardError = salida
            var texto = ""
            var ok = false
            do {
                try p.run()
                // Se lee antes de esperar, por lo mismo que en `conWhich()`.
                let datos = salida.fileHandleForReading.readDataToEndOfFile()
                p.waitUntilExit()
                texto = String(decoding: datos, as: UTF8.self)
                ok = p.terminationStatus == 0
            } catch {
                texto = error.localizedDescription
            }
            DispatchQueue.main.async { listo(ok, texto) }
        }
    }

    /// Cierra la app y la vuelve a abrir, cambiándola antes por `nueva` si se da.
    ///
    /// Lo hace un script aparte porque un programa no puede sustituirse ni abrirse a sí
    /// mismo mientras corre: espera a que esta app y su servidor hayan terminado, mueve
    /// el bundle viejo a un lado, pone el nuevo en su sitio y lo abre. Si el cambio
    /// falla —una app en /Applications sin ser administrador—, devuelve la vieja a su
    /// sitio, deja escrito el motivo en `fallo` para que Python no lo reintente en
    /// bucle, y abre la vieja.
    private func relanzar(sustituyendoPor nueva: URL? = nil, version: String = "",
                          fallo: URL? = nil) {
        let script = """
        APP_PID="$1"; SERVIDOR_PID="$2"; DESTINO="$3"; NUEVA="$4"; FALLO="$5"; VERSION="$6"
        while kill -0 "$APP_PID" 2>/dev/null; do sleep 0.2; done
        n=0
        while [ "$SERVIDOR_PID" != 0 ] && kill -0 "$SERVIDOR_PID" 2>/dev/null && [ $n -lt 50 ]; do
          sleep 0.2; n=$((n+1))
        done
        if [ -n "$NUEVA" ]; then
          APARTE="$(dirname "$NUEVA")/anterior-$$.app"
          if ERR=$(mv "$DESTINO" "$APARTE" 2>&1); then
            if ERR=$(mv "$NUEVA" "$DESTINO" 2>&1); then
              rm -rf "$APARTE"
              rm -f "$FALLO"
              xattr -dr com.apple.quarantine "$DESTINO" 2>/dev/null
            else
              mv "$APARTE" "$DESTINO"
              printf '%s\\n%s\\n' "$VERSION" "$ERR" > "$FALLO"
            fi
          else
            printf '%s\\n%s\\n' "$VERSION" "$ERR" > "$FALLO"
          fi
        fi
        exec /usr/bin/open "$DESTINO" --args \(Delegado.marcaRelanzada)
        """
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/bin/sh")
        p.arguments = ["-c", script, "radar-relanzar",
                       String(ProcessInfo.processInfo.processIdentifier),
                       String(servidor.pidPropio),
                       Bundle.main.bundleURL.path,
                       nueva?.path ?? "",
                       fallo?.path ?? "/dev/null",
                       version]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        do {
            try p.run()
        } catch {
            simpleAlerta("Die App konnte nicht neu gestartet werden",
                         "Beende sie und öffne sie von Hand wieder. \(error.localizedDescription)")
            return
        }
        traza("Neustart (Skript-PID \(p.processIdentifier))")
        NSApp.terminate(nil)
    }

    // MARK: Avisos
    //
    // El servidor busca solo cada pocas horas (`radar/automatica.py`) y apunta qué ha
    // traído cada búsqueda. Esto pregunta cada minuto si hay algo de lo que no se haya
    // avisado todavía y, si lo hay, pone el aviso de macOS con sonido —«3 licitaciones
    // nuevas», el reparto por perfil y los primeros títulos—. El texto lo escribe Python:
    // aquí solo se enseña.
    //
    // Con la aplicación delante no sale el aviso, solo el sonido: la propia bandeja ya
    // enseña «Búsqueda terminada: N nuevas», y un globo encima de la ventana que lo
    // está diciendo sobra.
    //
    // La app va firmada ad hoc, y macOS puede negarle los avisos. Entonces queda lo que
    // no necesita permiso: el sonido y el rebote del icono en el Dock, además del número.

    private func empezarAvisos() {
        guard relojAvisos == nil else { return }
        // `UNUserNotificationCenter` aborta si el binario no está dentro de un bundle con
        // identificador, que es lo que pasa al ejecutarlo suelto para depurar.
        if Bundle.main.bundleIdentifier != nil {
            UNUserNotificationCenter.current().delegate = self
        }
        actividad = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiatedAllowingIdleSystemSleep],
            reason: "Hinweise auf neue Ausschreibungen aus dem automatischen Abruf")
        let reloj = Timer(timeInterval: 60, repeats: true) { [weak self] _ in
            self?.mirarAvisos()
        }
        reloj.tolerance = 10
        RunLoop.main.add(reloj, forMode: .common)
        relojAvisos = reloj
    }

    private func mirarAvisos() {
        let url = Ajustes.base.appendingPathComponent("api/avisos")
        URLSession.shared.dataTask(with: url) { [weak self] datos, _, _ in
            guard let datos,
                  let json = try? JSONSerialization.jsonObject(with: datos) as? [String: Any],
                  let hasta = (json["hasta"] as? NSNumber)?.intValue
            else { return }
            DispatchQueue.main.async {
                guard let self else { return }
                let total = (json["total"] as? NSNumber)?.intValue ?? 0
                let avisar = json["avisos"] as? Bool ?? true
                if total > 0 && avisar {
                    self.avisar(titulo: json["titulo"] as? String ?? "Neue Ausschreibungen",
                                cuerpo: json["cuerpo"] as? String ?? "",
                                sonido: json["sonido"] as? Bool ?? true,
                                id: hasta)
                }
                self.marcarAvisado(hasta: hasta)
            }
        }.resume()
    }

    private func marcarAvisado(hasta: Int) {
        var peticion = URLRequest(url: Ajustes.base.appendingPathComponent("api/avisos/entregados"))
        peticion.httpMethod = "POST"
        peticion.setValue("application/json", forHTTPHeaderField: "Content-Type")
        peticion.httpBody = try? JSONSerialization.data(withJSONObject: ["hasta": hasta])
        URLSession.shared.dataTask(with: peticion).resume()
    }

    private func avisar(titulo: String, cuerpo: String, sonido: Bool, id: Int) {
        if NSApp.isActive && ventana.isVisible && !ventana.isMiniaturized {
            if sonido { NSSound(named: "Glass")?.play() }
            return
        }
        guard Bundle.main.bundleIdentifier != nil else {
            avisoSinPermiso(sonido: sonido)
            return
        }
        let centro = UNUserNotificationCenter.current()
        // La primera vez macOS pregunta; las siguientes contesta en el acto con lo que
        // se eligió (y con lo que se haya cambiado después en Ajustes del Sistema).
        centro.requestAuthorization(options: [.alert, .sound, .badge]) { concedido, error in
            DispatchQueue.main.async {
                guard concedido else {
                    traza("keine Erlaubnis für Mitteilungen: \(error?.localizedDescription ?? "abgelehnt")")
                    self.avisoSinPermiso(sonido: sonido)
                    return
                }
                let contenido = UNMutableNotificationContent()
                contenido.title = titulo
                contenido.body = cuerpo
                if sonido { contenido.sound = .default }
                let peticion = UNNotificationRequest(identifier: "novedades-\(id)",
                                                     content: contenido, trigger: nil)
                centro.add(peticion) { error in
                    guard let error else { return }
                    traza("Mitteilung konnte nicht angezeigt werden: \(error.localizedDescription)")
                    DispatchQueue.main.async { self.avisoSinPermiso(sonido: sonido) }
                }
            }
        }
    }

    private func avisoSinPermiso(sonido: Bool) {
        if sonido { NSSound(named: "Glass")?.play() }
        NSApp.requestUserAttention(.informationalRequest)
    }

    /// Con la aplicación delante, el aviso que llegue igualmente (de otra búsqueda que
    /// acaba de terminar, por ejemplo) se enseña: si ha llegado aquí es que se decidió
    /// ponerlo.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                willPresent notification: UNNotification,
                                withCompletionHandler completionHandler:
                                    @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .list, .sound])
    }

    /// Pulsar el aviso abre la ventana en la Bandeja con solo lo nuevo.
    func userNotificationCenter(_ center: UNUserNotificationCenter,
                                didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        DispatchQueue.main.async {
            self.mostrarVentana()
            self.web.evaluateJavaScript("window.verNovedades && window.verNovedades()")
            completionHandler()
        }
    }

    // MARK: PDF
    //
    // «Exportar PDF» en la Analítica y en las fichas de organismo y de competidor. Lo que
    // se imprime es la propia página, con la hoja de impresión de `styles.css` (sin barra
    // lateral ni botones, en claro aunque el Mac esté en oscuro, partida en páginas A4).

    private func exportarPDF(nombre: String) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = nombre
        panel.allowedContentTypes = [.pdf]
        panel.directoryURL = Ajustes.carpetaExportar()
        panel.canCreateDirectories = true
        panel.beginSheetModal(for: ventana) { [weak self] respuesta in
            guard let self, respuesta == .OK, let destino = panel.url else { return }
            Ajustes.recordarCarpeta(de: destino)
            // El panel ya ha preguntado si sustituirlo; la impresión no sobrescribe.
            try? FileManager.default.removeItem(at: destino)
            // Fuera de este bloque: la hoja del panel tiene que haberse ido antes de que
            // empiece la de la impresión.
            DispatchQueue.main.async { self.imprimir(en: destino) }
        }
    }

    private func imprimir(en destino: URL) {
        let info = NSPrintInfo(dictionary: [.jobSavingURL: destino])
        info.jobDisposition = .save
        info.paperSize = NSSize(width: 595.28, height: 841.89)  // A4, en puntos
        info.topMargin = 34
        info.bottomMargin = 34
        info.leftMargin = 34
        info.rightMargin = 34
        info.horizontalPagination = .fit
        info.verticalPagination = .automatic
        info.isHorizontallyCentered = false
        info.isVerticallyCentered = false
        let operacion = web.printOperation(with: info)
        operacion.showsPrintPanel = false
        operacion.showsProgressPanel = true
        operacion.jobTitle = destino.deletingPathExtension().lastPathComponent
        // Las dos cosas que evitan un PDF en blanco: la vista de impresión de WKWebView
        // nace con tamaño cero, y `run()` no le da tiempo a pintar; `runModal` sí.
        operacion.view?.frame = web.bounds
        operacion.runModal(for: ventana, delegate: self,
                           didRun: #selector(impresionTerminada(_:success:contextInfo:)),
                           contextInfo: nil)
    }

    @objc private func impresionTerminada(_ operacion: NSPrintOperation, success: Bool,
                                          contextInfo: UnsafeMutableRawPointer?) {
        let destino = operacion.printInfo.dictionary()[NSPrintInfo.AttributeKey.jobSavingURL]
            as? URL
        guard success, let destino, FileManager.default.fileExists(atPath: destino.path) else {
            simpleAlerta("Das PDF konnte nicht gespeichert werden",
                         "Der Vorgang wurde nicht abgeschlossen. Versuch es noch einmal.")
            return
        }
        NSWorkspace.shared.activateFileViewerSelecting([destino])
    }

    // MARK: Mensajes de la web

    func userContentController(_ controlador: WKUserContentController,
                               didReceive mensaje: WKScriptMessage) {
        // Solo la bandeja propia puede pedir esto. Cualquier otra página ya se abre en
        // el navegador (ver la navegación), pero el puente no se fía de eso.
        guard mensaje.frameInfo.request.url?.host == Ajustes.host,
              let datos = mensaje.body as? [String: Any],
              let accion = datos["accion"] as? String
        else { return }
        let version = datos["version"] as? String ?? ""
        traza("die Oberfläche verlangt „\(accion)“ (\(version))")

        switch accion {
        case "reiniciar":
            reiniciarTrasActualizar(version: version)
        case "instalar-app":
            instalarAppNueva(ruta: datos["ruta"] as? String ?? "", version: version)
        case "pdf":
            exportarPDF(nombre: datos["nombre"] as? String ?? "Ausschreibungsradar.pdf")
        case "insignia":
            // El número del icono en el Dock: lo nuevo desde la última visita. Cero lo
            // quita. Solo existe mientras la aplicación está abierta: macOS no deja
            // ponérselo a una aplicación cerrada.
            let numero = (datos["numero"] as? NSNumber)?.intValue ?? 0
            NSApp.dockTile.badgeLabel = numero > 0 ? String(numero) : nil
        default:
            break
        }
    }

    /// Copia de trabajo recién actualizada: rehacer la ventana y volver a abrirla.
    ///
    /// Si el servidor no es nuestro —un `start.command` que ya estaba corriendo— se le
    /// pide antes que se reinicie él, porque al cerrarse esta ventana no se para y
    /// seguiría con el código viejo en memoria. Y si la ventana no se puede rehacer, el
    /// camino de reserva es el del navegador: reiniciar el servidor y recargar la página.
    private func reiniciarTrasActualizar(version: String) {
        let deReserva = { [weak self] in
            _ = self?.web.evaluateJavaScript("window.reiniciarServidorYRecargar()")
        }
        guard sePuedeRehacer() else { deReserva(); return }

        if servidor.ajeno {
            var peticion = URLRequest(url: Ajustes.base.appendingPathComponent("api/reiniciar"))
            peticion.httpMethod = "POST"
            peticion.timeoutInterval = 5
            URLSession.shared.dataTask(with: peticion).resume()
        }
        rehacerApp { [weak self] ok, texto in
            if ok {
                self?.relanzar()
            } else {
                traza("Neubau fehlgeschlagen: \(texto.suffix(400))")
                deReserva()
            }
        }
    }

    /// App empaquetada: cambiarla por la que ha dejado preparada Python.
    ///
    /// La ruta viene de la web, así que se comprueba antes de mover nada: que sea un
    /// .app, que sea ESTA aplicación —mismo identificador— y que esté en la carpeta de
    /// datos, que es donde la deja `actualizacion._preparar_app()`.
    private func instalarAppNueva(ruta: String, version: String) {
        // Con los enlaces resueltos en los dos lados: macOS quita o pone «/private»
        // delante de /tmp y /var según a quién se le pregunte, y comparar una ruta
        // resuelta con otra sin resolver rechaza la buena.
        let resuelta = { (ruta: String) in
            URL(fileURLWithPath: ruta).resolvingSymlinksInPath().path
        }
        let nueva = URL(fileURLWithPath: resuelta(ruta))
        // Donde deja los datos `radar/rutas.py`: Application Support, o AUSSCHREIBUNGSRADAR_DATEN.
        let soporte = FileManager.default.urls(for: .applicationSupportDirectory,
                                               in: .userDomainMask).first?
            .appendingPathComponent("Ausschreibungsradar").path
        let permitidas = [soporte, ProcessInfo.processInfo.environment["AUSSCHREIBUNGSRADAR_DATEN"]]
            .compactMap { $0 }.filter { !$0.isEmpty }.map { resuelta($0) + "/" }
        let nuestra = Bundle(url: nueva)?.bundleIdentifier == Bundle.main.bundleIdentifier
        guard nueva.pathExtension == "app", nuestra,
              permitidas.contains(where: { nueva.path.hasPrefix($0) })
        else {
            traza("Installation von \(ruta) abgelehnt")
            simpleAlerta("Die neue Version wurde nicht installiert",
                         "Die vorbereitete App liegt nicht am erwarteten Ort (\(ruta)).")
            return
        }
        // …/data/actualizacion/nueva/Ausschreibungsradar.app → …/data/actualizacion/fallo.txt
        let fallo = nueva.deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("fallo.txt")
        relanzar(sustituyendoPor: nueva, version: version, fallo: fallo)
    }

    private func simpleAlerta(_ titulo: String, _ texto: String) {
        let alerta = NSAlert()
        alerta.messageText = titulo
        alerta.informativeText = texto
        alerta.addButton(withTitle: "Schließen")
        alerta.beginSheetModal(for: ventana, completionHandler: nil)
    }

    // MARK: Navegación

    /// Todo lo que no sea el propio radar se abre en el navegador de verdad.
    ///
    /// Las fichas llevan enlaces a la plataforma oficial y a los pliegos. Sin esto se
    /// navegaría a oeffentlichevergabe.de DENTRO de la ventana, y como aquí no hay
    /// barra de direcciones ni botón de atrás, la única salida sería cerrar la app.
    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow); return
        }
        if url.host == Ajustes.host || url.scheme == "about" || url.scheme == "data" {
            decisionHandler(.allow)
        } else {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        traza("Oberfläche geladen (\(webView.url?.absoluteString ?? "?"))")
    }

    /// Si la página no carga hay que decirlo: un WKWebView que falla se queda en blanco
    /// y, sin barra de direcciones, no hay nada en pantalla que sugiera qué ha pasado.
    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!,
                 withError error: Error) {
        traza("Fehler beim Laden: \(error.localizedDescription)")
        aviso.isHidden = false
        aviso.stringValue = "Die Oberfläche konnte nicht geladen werden: \(error.localizedDescription)"
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
                 withError error: Error) {
        self.webView(webView, didFail: navigation, withError: error)
    }

    /// `target="_blank"`: los enlaces de la ficha lo llevan, y un WKWebView sin esto
    /// simplemente no hace nada al pulsarlos.
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction,
                 windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    /// Las exportaciones (el CSV de la Bandeja y el Excel de Vencimientos) se sirven con
    /// `Content-Disposition: attachment` y se descargan (ver `decidePolicyFor` abajo); sin
    /// delegado, pulsar «Exportar» no hace absolutamente nada y no hay error que lo explique.
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse,
                 didBecome download: WKDownload) {
        download.delegate = self
    }

    /// Se descarga lo que el servidor manda como `attachment` y lo que WebKit no sabe
    /// enseñar. Mirar solo `canShowMIMEType` no bastaba: un CSV es texto, WebKit sabe
    /// enseñarlo, y «Exportar CSV» pintaba todas las líneas en la ventana —que no tiene
    /// botón de atrás— en lugar de guardar el fichero.
    func webView(_ webView: WKWebView,
                 decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disposicion = http.value(forHTTPHeaderField: "Content-Disposition"),
           disposicion.lowercased().hasPrefix("attachment") {
            decisionHandler(.download)
            return
        }
        decisionHandler(navigationResponse.canShowMIMEType ? .allow : .download)
    }

    /// Pregunta dónde guardarlo, como cualquier app de Mac. Hasta la 2.3 iba directo a
    /// Descargas sin preguntar. El diálogo se abre en la última carpeta elegida.
    func download(_ download: WKDownload,
                  decideDestinationUsing response: URLResponse,
                  suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = Ajustes.carpetaExportar()
        panel.canCreateDirectories = true
        panel.isExtensionHidden = false
        let ext = (suggestedFilename as NSString).pathExtension
        if !ext.isEmpty, let tipo = UTType(filenameExtension: ext) {
            panel.allowedContentTypes = [tipo]
        }
        panel.beginSheetModal(for: ventana) { respuesta in
            guard respuesta == .OK, let destino = panel.url else {
                completionHandler(nil)  // cancela la descarga
                return
            }
            Ajustes.recordarCarpeta(de: destino)
            // Si ya existía, el panel ha preguntado si sustituirlo y se ha dicho que sí.
            // WebKit, en cambio, cancela la descarga si el fichero existe.
            try? FileManager.default.removeItem(at: destino)
            completionHandler(destino)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        guard let url = download.progress.fileURL else { return }
        // El Finder con el fichero seleccionado, que es lo que dice «ya está».
        NSWorkspace.shared.activateFileViewerSelecting([url])
    }

    func download(_ download: WKDownload, didFailWithError error: Error,
                  resumeData: Data?) {
        // Cancelar en el diálogo de guardar también llega aquí, y eso no es un fallo.
        if (error as NSError).code == NSURLErrorCancelled { return }
        simpleAlerta("Die Datei konnte nicht gespeichert werden", error.localizedDescription)
    }
}

// MARK: - Arranque

let app = NSApplication.shared
app.setActivationPolicy(.regular)
let delegado = Delegado()
app.delegate = delegado
app.run()
