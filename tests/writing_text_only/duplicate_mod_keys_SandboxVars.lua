SandboxVars = {
    VERSION = 6,
    LanternFix = {
        -- Ne fait rien.
        CANDLE_Header = false,
        -- Le niveau de rouge RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.40
        CANDLE_Color_R = 0.4,
        -- Le niveau de vert RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.28
        CANDLE_Color_G = 0.28,
        -- Le niveau de bleu RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.20
        CANDLE_Color_B = 0.2,
        -- Jusqu'où la lumière peut porter, en cases. Minimum=1 Maximum=10 Par défaut=3
        CANDLE_Radius = 3,
        -- Ne fait rien.
        Empty = false,
        -- Ne fait rien.
        PROPANE_Header = false,
        -- Le niveau de rouge RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.50
        PROPANE_Color_R = 0.5,
        -- Le niveau de vert RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.42
        PROPANE_Color_G = 0.42,
        -- Le niveau de bleu RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.35
        PROPANE_Color_B = 0.35,
        -- Jusqu'où la lumière peut porter, en cases. Minimum=1 Maximum=15 Par défaut=8
        PROPANE_Radius = 8,
        -- Ne fait rien.
        Empty = false,
        -- Ne fait rien.
        HURRICANE_Header = false,
        -- Le niveau de rouge RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.50
        HURRICANE_Color_R = 0.5,
        -- Le niveau de vert RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.35
        HURRICANE_Color_G = 0.35,
        -- Le niveau de bleu RGB pour la couleur de cette source de lumière.<LINE>Plus il est élevé, plus la lumière est vive. Minimum=0.00 Maximum=0.50 Par défaut=0.28
        HURRICANE_Color_B = 0.28,
        -- Jusqu'où la lumière peut porter, en cases. Minimum=1 Maximum=15 Par défaut=7
        HURRICANE_Radius = 7,
        -- Ne fait rien.
        Empty = false,
        -- Ne fait rien.
        CANDLE_Header = false,
        -- Définit la luminosité de la lumière pour cet objet. Minimum=0.10 Maximum=2.00 Par défaut=0.50
        CandleLit_Strength = 0.5,
    },
    ProjectWriting = {
        -- Permet aux joueurs de dessiner à main levée sur les cartes et les pages. Désactivée, l'outil de dessin disparaît partout : les notes, les symboles et la gomme fonctionnent toujours, et les traits déjà tracés restent. Utile sur les serveurs chargés, où les traits sont ce que ce mod envoie de plus lourd.
        Freehand = false,
        -- Le maximum que quiconque peut écrire sur une page de cahier, de journal ou de feuille. 0 laisse le choix aux options du mod de chaque joueur. Utile sur les serveurs de jeu de rôle, où la même page est lue sur des écrans de toutes tailles. Minimum=0 Maximum=6000 Par défaut=0
        PageCharLimit = 0,
        -- La carte du monde et les cartes papier s'ouvrent avec les panneaux, boutons et le partage du jeu pour tous les joueurs, quel que soit le réglage de chacun dans les options du mod. Les packs de symboles et l'écriture sur papier restent. Pour les serveurs construits autour de la carte vanilla.
        VanillaMap = true,
    },
}
