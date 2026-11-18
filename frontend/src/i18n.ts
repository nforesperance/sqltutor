import type { Lang } from "./api";

const S = {
  fr: {
    appTitle: "Tuteur SQL", join: "Commencer", pseudonym: "Pseudonyme", code: "Code de participation",
    orCode: "ou", consent: "J'accepte que mes réponses soient enregistrées, de façon pseudonyme, à des fins de recherche.",
    joinHint: "N'utilise pas ton vrai nom : un pseudonyme suffit.",
    run: "Exécuter", submit: "Soumettre", help: "Aide", skip: "Passer", send: "Envoyer",
    yourResult: "Ton résultat", expected: "Résultat attendu", schema: "Schéma", tutor: "Tuteur",
    chatPlaceholder: "Pose une question au tuteur…", noResult: "Exécute ta requête pour voir le résultat.",
    rows: "ligne(s)", truncated: "(tronqué)", orderMatters: "L'ordre des lignes compte.",
    progress: "Progression", mastery: "Maîtrise estimée", logout: "Quitter", engine: "Moteur",
    oracle: "Connexion Oracle", connect: "Se connecter", disconnect: "Revenir au moteur d'entraînement",
    install: "Installer les tables du cours", replace: "Remplacer les tables existantes",
    dsn: "Hôte:port/service", user: "Utilisateur", password: "Mot de passe",
    oracleHint: "Utilise un schéma dédié : l'installation crée les tables client, produit, commande, ligne, membre, livre, emprunt. Le mot de passe n'est jamais enregistré.",
    close: "Fermer", solved: "Réussi", attempted: "Essayé", skipped: "Passé", new: "Nouveau",
    pretest: "Évaluation de départ", posttest: "Évaluation finale", assessHint: "Sans aide. Tu peux exécuter tes requêtes ; enregistre ta réponse pour chaque question.",
    save: "Enregistrer", saved: "Enregistré", finish: "Terminer l'évaluation", finishConfirm: "Terminer ? Tu ne pourras plus modifier tes réponses.",
    startPost: "Passer l'évaluation finale", allDone: "Tout est fait. Merci !", tutorTyping: "Le tuteur réfléchit…",
    shortcuts: "Ctrl+Entrée : exécuter · Ctrl+Maj+Entrée : soumettre", emulated: "Oracle (émulé sur SQLite)",
  },
  en: {
    appTitle: "SQL Tutor", join: "Start", pseudonym: "Pseudonym", code: "Participant code",
    orCode: "or", consent: "I agree that my answers are recorded, pseudonymously, for research purposes.",
    joinHint: "Do not use your real name: a pseudonym is enough.",
    run: "Run", submit: "Submit", help: "Help", skip: "Skip", send: "Send",
    yourResult: "Your result", expected: "Expected result", schema: "Schema", tutor: "Tutor",
    chatPlaceholder: "Ask the tutor a question…", noResult: "Run your query to see the result.",
    rows: "row(s)", truncated: "(truncated)", orderMatters: "Row order matters.",
    progress: "Progress", mastery: "Estimated mastery", logout: "Leave", engine: "Engine",
    oracle: "Oracle connection", connect: "Connect", disconnect: "Back to the practice engine",
    install: "Install the course tables", replace: "Replace existing tables",
    dsn: "Host:port/service", user: "User", password: "Password",
    oracleHint: "Use a dedicated schema: installing creates the tables client, produit, commande, ligne, membre, livre, emprunt. The password is never stored.",
    close: "Close", solved: "Solved", attempted: "Tried", skipped: "Skipped", new: "New",
    pretest: "Initial assessment", posttest: "Final assessment", assessHint: "No help. You can run your queries; save your answer for each question.",
    save: "Save", saved: "Saved", finish: "Finish the assessment", finishConfirm: "Finish? You will not be able to change your answers.",
    startPost: "Take the final assessment", allDone: "All done. Thank you!", tutorTyping: "The tutor is thinking…",
    shortcuts: "Ctrl+Enter: run · Ctrl+Shift+Enter: submit", emulated: "Oracle (emulated on SQLite)",
  },
} as const;

export type Key = keyof typeof S.fr;
export const t = (lang: Lang, k: Key): string => S[lang]?.[k] ?? S.fr[k];
