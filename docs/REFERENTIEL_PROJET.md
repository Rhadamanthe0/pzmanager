# Référentiel du projet PZManager

Statut : **VALIDÉ — 2026-10-24**.
Responsable : directeur.

Les propositions restent à valider ; les documents liés ne sont pas approuvés implicitement.

## 1. Présentation du projet

**Existant.** PZManager administre Project Zomboid Build 42 sous Linux par CLI `pzm`, interface Discord facultative et annonces aux joueurs.

**Périmètre proposé.** Code, tests, modèles, CI, documentation, versionnement. Exclus : données locales ignorées, exploitation active, administration externe, modification du jeu ; exports sans régénération imposée.

## 2. Spécifications fonctionnelles

**Critères proposés.**

- Installation : chemins, identités, unités, paramètres ; prérequis manquants explicités ; disponibilité réelle du jeu avant « prêt ».
- Cycle de vie : sérialisation, contrôles avant JVM, délais et annonces respectés ; arrêt permettant la sauvegarde ; échecs remontés.
- Console : commande validée vers FIFO, réponse attribuable distincte du silence ; « rcon » ne signifie pas RCON TCP.
- Sauvegarde : publication après copie complète ; dernier résultat valable préservé après interruption ; snapshot à chaud sans garantie applicative ; rétention par classes préservant les récupérations nécessaires.
- Restauration complète, personnage ou zone : source et périmètre validés avant mutation ; application serveur prouvé arrêté ; aperçus sans modification du monde ; remplacement limité, récupération vérifiable après échec/interruption ; carte aux tuiles demandées, toutes hauteurs.
- Reset/wipe : suppressions explicites, arrêt prouvé et sauvegarde réussie avant destruction ; options de conservation respectées ; wipe des chunks couvrant la sélection et métadonnées de cellule.
- Accès : fermé par défaut ; validation SteamID, comptes et mots de passe ; retrait d’accès sans suppression implicite du personnage ; ancienneté inconnue ne justifiant pas une purge.
- Maintenance (approuvé le 2026-12-21) : distinguer jeu/mods et source indisponible/absence de mise à jour ; respecter verrous, délais, annonces et redémarrage demandé (machine ou service seul). Le redémarrage demandé de la machine a toujours lieu, quel que soit l’état d’un service. Un verrou ou une opération en cours peut reporter ce redémarrage, sans l’annuler, le temps de terminer, dans un délai borné. Si le budget mémoire `pz.slice` (§3) est refusé, la maintenance n’a pas lieu et la machine ne redémarre pas. Une alerte le signale.
- Writing : avant la JVM, serveur arrêté, conserver le texte, retirer les dessins visés avec validation native ; format/prérequis invalides refusés avant mutation.
- Discord : appelants autorisés et espaces configurés ; arguments `pzm` sans shell ; erreurs, délais dépassés et résultats partiels explicites.
- Mods proposés (approuvé le 2027-01-02) : dans le salon forum configuré, le bot répond une seule fois à chaque nouveau post, quel que soit son auteur, même si le post est créé pendant son arrêt. La réponse est publiée sans relecture humaine. Pour chaque mod cité, elle dit si chaque règle, sauf celle sur les propositions déjà faites, est « respectée », « non respectée » ou « non vérifiée », avec la source. Elle dit une fois par post si un mod cité a déjà été proposé. Si le post ne contient aucun lien vers un mod Steam, elle le dit et ne juge que la règle sur les propositions déjà faites, d’après le nom du post. Les règles sont :
  - le mod est compatible avec la Build 42 et fonctionne, d’après deux pages au plus de ses commentaires Steam ; un commentaire antérieur à la dernière mise à jour du mod ne suffit ni pour « respectée » ni pour « non respectée » ;
  - sa dernière mise à jour date d’août 2026 ou après ;
  - il a été créé il y a plus de 30 jours ;
  - il ne contient aucune musique ; les bruitages, et les outils pour créer de la musique, sont acceptés ; un fichier audio de plus de 30 secondes ou nommé comme une musique est cité, et la règle est « non vérifiée » ;
  - il n’a pas déjà été proposé dans le salon, posts fermés compris, d’après les liens Steam puis le nom du post. La réponse donne le lien de l’ancien post et la marque entre crochets de son titre : admis, refusé, autre marque ou sans marque. Cette marque ne dit pas si le post est ouvert ou fermé. Hors le cas de l’ancien premier message illisible ci-dessous, la règle est « non respectée » si les deux posts ont des liens Steam et que tous ceux de l’un sont dans l’autre. Elle l’est aussi si les deux posts ont le même nom et que l’un n’a aucun lien Steam. Un doublon seulement possible donne « non vérifiée » : une partie des liens en commun, un même nom aux liens différents, ou un nom proche. Si des liens sont communs, la réponse nomme le mod commun par son numéro Steam. Si l’ancien premier message est illisible, seuls les liens de son titre sont connus. Le doublon est alors certain seulement si ce titre contient tous les liens du nouveau post. Il l’est aussi si le nouveau post a le même nom et n’a aucun lien Steam. Après une lecture incomplète sans doublon trouvé, la règle est aussi « non vérifiée ».

  Sans preuve suffisante, la règle est « non vérifiée ». La réponse rappelle les deux règles que jugent les Game Masters : le mod est significativement bénéfique au RP, sans impact négatif sur celui-ci, et cohérent avec l’univers Exitium Film. Le bot n’admet et n’installe aucun mod.
- Supervision : disponibilité, mémoire, blocages et notifications selon leur source ; mesure absente sans valeur inventée.

Détails : [USAGE](USAGE.md), [Writing](WRITING_TEXT_ONLY.md), [Discord](DISCORD_BOT.md).

## 3. Architecture technique — DAT

**Existant.** Bash orchestre, Python traite données/Discord, Java lit formats natifs ; SQLite et binaires du jeu persistent. Bibliothèques communes : configuration, verrous, état. Adaptateurs Discord → argv CLI → métier → helpers → services/fichiers ; FIFO → jeu, journaux/état → réponses/disponibilité. systemd pilote serveur, tâches et bot ; SteamCMD/Workshop fournissent jeu/mods ; Google Sheets reçoit le versionnement.

Racine Zomboid : mondes, comptes, configuration ; sauvegardes, ancienneté, récupération : cycles distincts. Journal transactionnel hors racine, survivant à son déplacement. `.env` porte configuration/secrets ; compte dédié, dont le seul droit root est le redémarrage de la machine. L'installateur, lancé en root, installe Java, les scripts root et le sudoers, même sur une installation existante. Les mises à jour du système mettent Java à jour. Modifier un autre modèle que celui du sudoers n’actualise pas les installations existantes.

Un fichier « maintenance en cours » est créé juste avant la demande d’arrêt du jeu. Même après un échec, il reste en place jusqu’à ce que la maintenance valide le démarrage du jeu ou que le redémarrage de la machine soit accepté. Une maintenance qui trouve ce fichier relance d’abord le jeu. Si l’état du jeu ou du monde interdit cette relance, ou si elle échoue, la maintenance s’arrête en échec avec une alerte.

**Mods proposés (approuvé le 2027-01-02).** Le bot lit les données publiques de Steam et télécharge le mod hors des dossiers du jeu, dans des limites de taille et de nombre, et n’exécute jamais son contenu. Une IA externe, appelée avec une clé OpenCode rangée dans `.env`, juge les commentaires sans aucun outil. Elle reçoit seulement des données publiques de Steam. Le code vérifie que chaque commentaire cité figure mot pour mot sur la page Steam. Il établit lui-même les dates et la liste des fichiers audio. Le bot garde dans SQLite les posts déjà traités et les identifiants Steam des anciens premiers messages. Un plafond quotidien limite les appels à l’IA. Si une lecture, un téléchargement ou un appel échoue, ou si le plafond est atteint, la règle concernée est « non vérifiée ». Exception : un doublon certain déjà trouvé reste « non respectée » malgré une lecture incomplète.

**Cible proposée.** Contrôles dans le composant responsable, erreurs jusqu’à l’appelant, données externes/sauvegardées validées avant commande/chemin/SQL/écriture. Secrets/états privés réservés au propriétaire, chemins non fiables refusés, protections systemd préservées ; paramètres appelant sans preuve d’autorisation/verrou. Transaction inachevée : démarrage interdit jusqu’à récupération choisie et vérifiée, sans effacer les preuves ni reprendre automatiquement l’écriture.

**Exécution existante.** Debian/Ubuntu, systemd, cgroup v2 ; budget `pz.slice` partagé jeu/gestion, sans swap ; un seul compte pour le jeu et la gestion ; un `.env` qui désigne deux comptes différents est refusé. **Cible proposée.** Préserver ce budget et ses refus. [ARCHITECTURE](ARCHITECTURE.md).

## 4. Contraintes et invariants

**Approuvés.** Verrou SERVERCTL résolu à l’acquisition, inutile aux lectures/ExecStartPre confiné ; ordre WORLD → SERVERCTL, FD hérité, aucun verrou vivant supprimé ni chemin remplaçable par un tiers. Writing : monde propre sans compilateur ; dessins avec JDK compatible distinct de la JRE Steam, `--release` préservé et copies de récupération.

Tests isolés et règles Git : [consignes du dépôt](../AGENTS.md). Une simulation ne valide ni le vrai jeu ni l’hôte systemd ; un contrôle indisponible reste non vérifié. Une passe propre exige la réussite de tous les contrôles requis ; les contrôles facultatifs non exécutés restent signalés. Fusion après CI verte, branche à jour, revues achevées et discussions résolues ; vérification finale des conversations par API paginée et utilisation du SHA attendu.

## 5. Décisions structurantes

**Limites proposées.** Corrections sans refonte ni dépendance nouvelle, sauf l’IA externe approuvée pour les mods proposés (§3). Besoin, contrat public, frontières de sécurité, migration/compatibilité des données et production : décision du directeur. Travaux préexistants préservés, sans publication implicite.

## 6. Règles de maintien du référentiel

Toute modification de ce référentiel, règles comprises, exige l’accord explicite du responsable du projet sur les changements précis proposés. Prépare les changements hors du fichier jusqu’à cet accord.

Conserve une seule source par fait, exigence ou décision. À chaque révision, élimine les doublons, références périmées, détails volatils et phrases peu utiles. Résous les contradictions à partir des décisions approuvées ; sinon, signale-les au directeur. Reformule avec précision et concision sans perdre de nuance nécessaire, d’invariant ou de décision approuvée. Privilégie les responsabilités, interfaces, contrats et choix durables à l’inventaire du code. Distingue faits observés, décisions approuvées, propositions et inconnues. Vérifie les liens relatifs ; ne change jamais une exigence pour masquer un écart du code.

Avant toute création ou modification, relis chaque phrase ajoutée ou modifiée isolément, mot par mot, puis dans son contexte. Chaque phrase doit apporter une information nécessaire, exacte et non redondante ; chaque mot doit contribuer au sens. Répète la relecture de toutes les modifications jusqu’à deux passes locales complètes consécutives sans amélioration sur le même texte.

Relis ensuite le document entier, de la première à la dernière section : cohérence, répétitions, lacunes, contradictions, obsolescence, liens et compréhension sans historique. Exige deux passes globales complètes consécutives sans amélioration sur le même texte. Toute correction annule la passe et remet à zéro son compteur ; si elle survient pendant une revue globale, recommence les passes locales sur les phrases touchées, puis les passes globales. Une variante de style sans gain de précision, utilité, exactitude, clarté ou concision n’est pas une amélioration.

N’écris que les modifications approuvées. Vérifie que le fichier enregistré correspond au texte autorisé.
