"""Los términos alemanes de los perfiles, en los idiomas de los países vecinos.

Los perfiles están escritos en alemán y en inglés. En Austria y en media Suiza basta,
pero un pliego neerlandés dice «informatiebeveiliging» y uno de Ginebra «sécurité de
l'information»: sin esto, de los Países Bajos solo entraría lo que lleva «phishing» o
«awareness» en el texto.

Se traduce el término del perfil en lugar de añadir términos nuevos al fichero de cada
uno por dos motivos. Así vale también para quien ya tiene los suyos retocados, que no
recibe la plantilla nueva. Y respeta lo que ha decidido: quien quita «Schulung» de un
perfil lo quita en todos los idiomas, y una traducción sigue siendo fuerte, ambigua,
contexto o exclusión según lo que sea su original.

Solo se aplica a las fichas de los vecinos (`matching.evaluar`): lo alemán se evalúa
exactamente igual que antes.

Las claves van normalizadas (`model.normalizar`: minúsculas, sin tildes ni diéresis). Las
traducciones se rigen por las mismas reglas que cualquier término: anclan al principio de
palabra y crecen por la derecha.

⚠️ Si cambias la tabla, sube `VERSION_IDIOMAS`: es lo que hace que se vuelva a evaluar lo
ya guardado.
"""

from __future__ import annotations

from .model import normalizar

VERSION_IDIOMAS = "1"

EQUIVALENTES: dict[str, tuple[str, ...]] = {
    # --- Concienciación
    "phishing": ("hameçonnage",),
    "social engineering": ("ingénierie sociale", "ingegneria sociale"),
    "security awareness": (
        "securitybewust", "security-bewust", "security bewust",
        "sensibilisation à la sécurité de l'information",
        "sensibilisation à la sécurité informatique", "sensibilisation à la cybersécurité"),
    "sicherheitsbewusstsein": (
        "beveiligingsbewust", "informatiebeveiligingsbewust", "cyberbewust",
        "consapevolezza della sicurezza"),
    "sicherheitsschulung": ("beveiligingstraining", "securitytraining", "security training"),
    "cybersicherheitsschulung": ("cybertraining", "formation en cybersécurité"),
    "datenschutzschulung": ("privacytraining", "privacy training", "avg-training"),
    "sensibilisier": ("bewustwording", "bewustzijn", "sensibilisation", "sensibiliser",
                      "sensibilizzazione"),
    "schulung": ("training", "opleiding", "cursus", "formation", "formazione"),
    "fortbildung": ("bijscholing", "nascholing"),
    # --- Seguridad de la información
    "cybersicherheit": ("cyberbeveiliging", "cyberveiligheid", "cyberweerbaarheid",
                        "cybersécurité", "cybersicurezza"),
    "it-sicherheit": ("it-beveiliging", "ict-beveiliging", "ict beveiliging", "ict-security",
                      "it-security", "it security", "sécurité informatique",
                      "sicurezza informatica"),
    "informationssicherheit": ("informatiebeveiliging", "informatieveiligheid",
                               "sécurité de l'information", "sécurité des informations",
                               "sicurezza delle informazioni", "sicurezza dell'informazione"),
    "datensicherheit": ("gegevensbeveiliging", "databeveiliging", "sécurité des données",
                        "sicurezza dei dati"),
    "cyberangriff": ("cyberaanval", "cyberattaque", "attacco informatico"),
    "schadsoftware": ("logiciel malveillant", "logiciels malveillants"),
    "sicherheitsvorfall": ("beveiligingsincident", "incident de sécurité"),
    "datenpanne": ("datalek",),
    "penetrationstest": ("penetratietest", "test d'intrusion", "tests d'intrusion",
                         "test di penetrazione"),
    "schwachstellenmanagement": ("kwetsbaarhedenbeheer", "gestion des vulnérabilités"),
    "angriffserkennung": ("détection d'intrusion", "détection des intrusions"),
    "identitatsmanagement": ("identiteitsbeheer", "gestion des identités"),
    # --- Correo
    "e-mail-sicherheit": ("e-mailbeveiliging", "emailbeveiliging", "e-mail beveiliging",
                          "mailbeveiliging", "sécurité de la messagerie",
                          "sécurité des e-mails", "sicurezza della posta elettronica"),
    "e-mail-verschlusselung": ("e-mailversleuteling", "e-mailencryptie", "veilig mailen",
                               "beveiligd mailen", "chiffrement des e-mails",
                               "messagerie sécurisée"),
    "mailserver": ("serveur de messagerie",),
    "verschlusselung": ("versleuteling", "encryptie", "chiffrement", "crittografia"),
    "authentifizierung": ("authenticatie", "authentification", "autenticazione"),
    "virenschutz": ("antivirus",),
    # --- Exclusiones
    "cybermobbing": ("cyberpesten", "cyberharcèlement"),
    "objektschutz": ("objectbeveiliging", "gardiennage"),
}

# Los que fuera de Alemania significan otra cosa: en vez de sumarles equivalentes, se cambian
# por ellos. «KRITIS» es allí la infraestructura crítica, pero como término ancla al
# principio de palabra y casa con «kritisch», que en un pliego neerlandés sale a cada paso.
SUSTITUIDOS: dict[str, tuple[str, ...]] = {
    "kritis": ("kritische infrastruktur", "kritischer infrastruktur", "kritischen infrastruktur",
               "kritieke infrastructuur", "vitale infrastructuur", "infrastructure critique",
               "infrastructures critiques", "infrastruttura critica", "infrastrutture critiche"),
}


# Equivalentes que solo valen en un país. «Training» es como se dice allí «Schulung», pero en
# un texto alemán es otra palabra, que el perfil no pide: en Austria metía en Security
# Awareness los ordenadores de un «Cybercrime Trainingscenter».
SOLO_EN: dict[str, str] = {"training": "NL", "cursus": "NL"}


def _con_las_dos_comillas(termino: str) -> tuple[str, ...]:
    """«l'information» circula con el apóstrofo recto y con el tipográfico."""
    return (termino, termino.replace("'", "’")) if "'" in termino else (termino,)


def ampliar(terminos: list[str], land: str | None = None) -> list[str]:
    """Los mismos términos y, detrás, sus equivalentes. Sin repetir ninguno.

    Con `land`, sin los que son de otro país (`SOLO_EN`); sin él, todos.

    Los de `SUSTITUIDOS` son la excepción: de esos quedan solo los equivalentes."""
    salida = [t for t in terminos if normalizar(t).strip() not in SUSTITUIDOS]
    vistos = {normalizar(t).strip() for t in salida}
    for termino in terminos:
        clave = normalizar(termino).strip()
        for otro in EQUIVALENTES.get(clave, ()) + SUSTITUIDOS.get(clave, ()):
            if land and SOLO_EN.get(otro, land) != land:
                continue
            for forma in _con_las_dos_comillas(otro):
                if normalizar(forma) not in vistos:
                    vistos.add(normalizar(forma))
                    salida.append(forma)
    return salida
