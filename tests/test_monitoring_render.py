"""Rendu exact de l'embed « Monitoring serveur » (décision D195 v14)."""
import types
import unittest
from unittest.mock import patch

from test_sec_markdown import bot, _serveur, _nom_champ_serveur, _champ_serveur


def _champ(embed, nom):
    return next(f for f in embed.fields if f["name"] == nom)


def _modele():
    s = _serveur(None)
    s.update(
        pid=123, uptime=4 * 3600 + 49 * 60, players=0, srv_fps=9.7,
        service_state="active",
        mem={"MemTotal": int(30.6 * 1048576), "MemAvailable": int(22.4 * 1048576)},
        memory_noncache_bytes=int(4.8 * 2**30),
        memory_limit_bytes=20 * 2**30,
        gc=(int(1.8 * 1024), 12, 12, int(1.8 * 1024), 0.1, 1.0),
        temps={"cpu": 47, "gpu": 45, "nvme": 40, "ram": 43},
        disk=types.SimpleNamespace(free=158_000_000_000, total=493_750_000_000),
        cpu_cores=[0, 15, 10, 35],
        game_net={"pps_sent": 0, "pps_recv": 0,
                  "recv_pps_max_client": 0, "recv_pps_max_name": None},
    )
    return s


class MonitoringRender(unittest.TestCase):
    def test_modele_valide_valeurs_directeur(self):
        with patch.object(bot, "_xmx_gb", return_value=16):
            embed = bot._monitoring_embed(_modele())
        self.assertEqual(embed.title, "📊 Monitoring serveur")
        self.assertEqual(_nom_champ_serveur(embed),
                         "Serveur · 🟢 actif · ⏱️ 4h 49m")
        for champ in embed.fields:
            self.assertNotIn("**", champ["name"])
        self.assertEqual(_champ_serveur(embed),
                         "👥 **0** joueur · 📡 **0**↑/**0**↓ paq/s "
                         "(client max **0%** du cap) · **9.7** fps")
        self.assertEqual(_champ(embed, "🧠 RAM de PZ")["value"],
                         "hors cache : **4.8 / 20 Go** `██░░░░░░░░` **24%**\n"
                         "heap du jeu **1.8 / 16 Go** · **12%**")
        self.assertEqual(_champ(embed, "🖥️ RAM de la machine")["value"],
                         "**22.4 Go** dispo / 30.6 (**27%** utilisée hors cache) "
                         "`███░░░░░░░`")
        self.assertEqual(_champ(embed, "🌡️ Températures")["value"],
                         "CPU **47°C** · GPU **45°C**\nNVMe **40°C** · RAM **43°C**")
        self.assertEqual(_champ(embed, "⚙️ CPU (1 min)")["value"],
                         "moyenne coeurs **15%** · coeur le plus utilisé **35%**")
        self.assertEqual(_champ(embed, "🗄️ Disque libre")["value"], "**158 Go** (32%)")

    def test_largeur_visible_ligne_ram_pz_sans_markdown(self):
        with patch.object(bot, "_xmx_gb", return_value=16):
            ligne = _champ(bot._monitoring_embed(_modele()), "🧠 RAM de PZ")["value"].splitlines()[0]
        visible = ligne.replace("**", "").replace("`", "")
        self.assertEqual(visible, "hors cache : 4.8 / 20 Go ██░░░░░░░░ 24%")
        self.assertEqual(len(visible), 39)

    def test_cinq_etats_dans_le_nom_du_champ(self):
        cas = (
            ({"pid": 123, "service_state": "active", "uptime": 3600},
             "Serveur · 🟢 actif · ⏱️ 1h 0m"),
            ({"pid": None, "service_state": "inactive", "uptime": None, "players": 0},
             "Serveur · 🔴 inactif · ⏱️ —"),
            ({"pid": None, "service_state": "activating", "uptime": None},
             "Serveur · 🟠 démarrage · ⏱️ —"),
            ({"pid": None, "service_state": "deactivating", "uptime": None},
             "Serveur · 🟠 arrêt · ⏱️ —"),
            ({"pid": None, "service_state": "unknown", "uptime": None},
             "Serveur · 🟠 état indéterminé · ⏱️ —"),
        )
        for maj, attendu in cas:
            with self.subTest(attendu=attendu):
                s = _serveur("fixture")
                s.update(maj)
                self.assertEqual(_nom_champ_serveur(bot._monitoring_embed(s)), attendu)

    def test_inactif_garde_zero_joueur(self):
        s = _serveur("fixture")
        s.update(pid=None, service_state="inactive", uptime=None, players=0)
        embed = bot._monitoring_embed(s)
        self.assertIn("👥 **0** joueur", _champ_serveur(embed))

    def test_accord_joueurs(self):
        for joueurs, attendu in ((0, "👥 **0** joueur"), (1, "👥 **1** joueur"),
                                 (2, "👥 **2** joueurs")):
            with self.subTest(joueurs=joueurs):
                s = _serveur("fixture")
                s.update(players=joueurs)
                self.assertTrue(_champ_serveur(bot._monitoring_embed(s)).startswith(attendu))

    def test_joueurs_reseau_fps_absents_valeur_tiret(self):
        s = _serveur("fixture")
        s.update(players=None, game_net=None, net=None, srv_fps=None)
        self.assertEqual(_champ_serveur(bot._monitoring_embed(s)), "—")

    def test_ram_pz_mesure_manquante_et_plafond_non_confirme(self):
        s = _serveur("fixture")
        s.update(memory_limit_bytes=20 * 2**30)
        valeur = _champ(bot._monitoring_embed(s), "🧠 RAM de PZ")["value"]
        self.assertEqual(valeur, "hors cache : — / 20 Go · mesure indisponible\nheap du jeu —")

        s = _serveur("fixture")
        valeur = _champ(bot._monitoring_embed(s), "🧠 RAM de PZ")["value"]
        self.assertEqual(valeur, "hors cache : — · plafond non confirmé\nheap du jeu —")

    def test_aucun_pied_ni_horodatage_ni_anciens_libelles(self):
        embed = bot._monitoring_embed(_modele())
        self.assertIsNone(embed.footer)
        self.assertIsNone(embed.timestamp)
        textes = [embed.title or ""] + [f["name"] + f["value"] for f in embed.fields]
        for texte in textes:
            self.assertNotIn("plafond Linux", texte)
            self.assertNotIn("résidente", texte)
            self.assertNotIn("maj toutes les", texte)

    def test_titre_cpu_intervalle_non_multiple_de_60(self):
        s = _serveur("fixture")
        s.update(cpu_cores=[10, 20])
        with patch.object(bot, "MONITORING_INTERVAL", 90):
            embed = bot._monitoring_embed(s)
        self.assertEqual(_champ(embed, "⚙️ CPU (90s)")["value"],
                         "moyenne coeurs **15%** · coeur le plus utilisé **20%**")


if __name__ == "__main__":
    unittest.main()
