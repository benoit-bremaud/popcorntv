# UX writing

Voice, rules and the fixed strings of the interface in French and English (decision D3 B: both
languages, chosen per profile, French first; layouts are sized on the French string).

Strings are extracted to message files in #400; this table is their first version, not a second
source once the files exist.

## Voice

- Plain, warm, short. A relative who has never used a media server understands every word.
- French uses **vous** on shared screens and in messages; the profile picker asks
  "Qui regarde ?".
- No server vocabulary on a viewer screen: no "transcode", "session", "token", "HLS", "TMDB"
  (owner screens may name them).
- Sentence case everywhere; no final period on a label, a button or a heading; a period on full
  sentences.
- French typography: a narrow no-break space (U+202F) before `? ! ;` and inside « », a no-break
  space (U+00A0) before `:` and between a number and its unit; "…" as one character.

## Rules

| Element | Rule | Example (FR / EN) |
|---|---|---|
| Button | A verb that names the result; four words at most | Lire / Play — Reprendre / Resume |
| Destructive button | Verb + object, repeated in the dialog title | Supprimer le profil / Delete profile |
| Dialog | Title = the question; body = the consequence; buttons = the two answers, never "OK / Annuler" alone | Supprimer « Léa » ? / Delete "Léa"? |
| Error | What happened, then what to do; no code, no blame | Connexion au serveur impossible. Réessayez dans un instant. |
| Empty state | What will appear here, then the one action | Rien à reprendre pour l'instant. |
| Field label | A noun; the hint says the format | Mot de passe — 12 caractères au moins |
| Link | Says where it goes; never "cliquez ici" | Voir tous les films / See all films |
| Duration | `1 h 42`, `42 min`; remaining time "Encore 23 min" / "23 min left" | — |
| Count | Agreed in number, written as an ICU plural (`{count, plural, one {…} other {…}}`; French `one` covers 0 and 1): "1 épisode", "12 épisodes" | — |
| Accessible name | The visible label first, then the context | "Lire Dune" for a Play button on a card |

## Strings

### Navigation and common actions

| Key | Français | English |
|---|---|---|
| nav.home | Accueil | Home |
| nav.films | Films | Films |
| nav.series | Séries | Series |
| nav.documentaries | Documentaires | Documentaries |
| nav.discover | Découvrir | Discover |
| nav.search | Rechercher | Search |
| nav.admin | Administration | Administration |
| action.play | Lire | Play |
| action.resume | Reprendre | Resume |
| action.restart | Revoir depuis le début | Start over |
| action.trailer | Bande-annonce | Trailer |
| action.back | Retour | Back |
| action.close | Fermer | Close |
| action.cancel | Annuler | Cancel |
| action.save | Enregistrer | Save |
| action.retry | Réessayer | Try again |
| action.undo | Annuler l'action | Undo |
| action.markWatched | Marquer comme vu | Mark as watched |
| action.markUnwatched | Marquer comme non vu | Mark as unwatched |
| action.wish | Ajouter à mes envies | Add to my wishlist |
| action.unwish | Retirer de mes envies | Remove from my wishlist |

### Sign-in and profiles

| Key | Français | English |
|---|---|---|
| auth.title | Connexion | Sign in |
| auth.username | Nom d'utilisateur | Username |
| auth.password | Mot de passe | Password |
| auth.submit | Se connecter | Sign in |
| auth.wrong | Nom d'utilisateur ou mot de passe incorrect. | Wrong username or password. |
| auth.rateLimited | Trop d'essais. Réessayez dans {minutes} min. | Too many attempts. Try again in {minutes} min. |
| auth.linkExpired | Ce lien n'est plus valable. Demandez-en un nouveau à la personne qui gère PopCornTV. | This link is no longer valid. Ask the person who manages PopCornTV for a new one. |
| auth.signOut | Se déconnecter | Sign out |
| profiles.title | Qui regarde ? | Who's watching? |
| profiles.manage | Gérer les profils | Manage profiles |
| profiles.add | Ajouter un profil | Add a profile |
| profiles.name | Nom du profil | Profile name |
| profiles.kids | Enfant | Kids |
| profiles.deleteTitle | Supprimer « {name} » ? | Delete "{name}"? |
| profiles.deleteBody | Sa progression et ses envies seront effacées. | Its progress and wishlist will be erased. |
| profiles.lastOne | Le dernier profil ne peut pas être supprimé. | The last profile cannot be deleted. |

### Catalogue and title

| Key | Français | English |
|---|---|---|
| home.continue | Reprendre la lecture | Continue watching |
| home.recent | Ajouts récents | Recently added |
| home.byGenre | {genre} | {genre} |
| list.seeAll | Tout voir | See all |
| title.seasons | Saison {n} | Season {n} |
| title.episodes | {count, plural, one {# épisode} other {# épisodes}} | {count, plural, one {# episode} other {# episodes}} |
| title.remaining | Encore {duration} | {duration} left |
| title.watched | Vu | Watched |
| title.audio | Audio | Audio |
| title.subtitles | Sous-titres | Subtitles |
| title.subtitlesOff | Désactivés | Off |
| title.copy | Version | Version |
| title.whereToWatch | Où regarder | Where to watch |
| title.inLibrary | Dans ma bibliothèque | In my library |
| search.placeholder | Titre, acteur, actrice | Title, actor |
| search.results | {count, plural, one {# résultat} other {# résultats}} pour « {query} » | {count, plural, one {# result} other {# results}} for "{query}" |

### Player

| Key | Français | English |
|---|---|---|
| player.pause | Pause | Pause |
| player.back10 | Reculer de 10 secondes | Back 10 seconds |
| player.forward10 | Avancer de 10 secondes | Forward 10 seconds |
| player.mute | Couper le son | Mute |
| player.unmute | Rétablir le son | Unmute |
| player.fullscreen | Plein écran | Full screen |
| player.exitFullscreen | Quitter le plein écran | Exit full screen |
| player.position | {elapsed} sur {total} | {elapsed} of {total} |
| player.starting | Démarrage… | Starting… |
| player.buffering | Chargement… | Loading… |
| player.next | Épisode suivant | Next episode |
| player.nextIn | Épisode suivant dans {seconds} s | Next episode in {seconds} s |
| player.nextCancel | Rester ici | Stay here |
| player.ended | Terminé | Finished |
| player.error | La lecture s'est arrêtée. | Playback stopped. |
| player.errorAction | Reprendre où j'en étais | Resume where I was |
| player.takenOver | La lecture a repris sur un autre appareil. | Playback moved to another device. |

### Empty, error and offline states

| Key | Français | English |
|---|---|---|
| empty.catalogOwner | Votre bibliothèque est vide. Ajoutez un dossier pour commencer. | Your library is empty. Add a folder to start. |
| empty.catalogViewer | Rien à regarder pour l'instant. La personne qui gère PopCornTV doit ajouter des films. | Nothing to watch yet. The person who manages PopCornTV needs to add films. |
| empty.continue | Rien à reprendre pour l'instant. | Nothing to resume yet. |
| empty.search | Aucun résultat pour « {query} ». Vérifiez l'orthographe ou essayez un autre titre. | No result for "{query}". Check the spelling or try another title. |
| empty.notifications | Aucune notification. | No notifications. |
| empty.wishlist | Vos envies apparaîtront ici. | Your wishlist will appear here. |
| error.generic | Quelque chose n'a pas fonctionné. | Something went wrong. |
| error.offline | Connexion au serveur impossible. Vérifiez votre réseau, puis réessayez. | Cannot reach the server. Check your network, then try again. |
| error.discoverUnavailable | Les suggestions sont indisponibles pour le moment. | Suggestions are unavailable right now. |
| notFound.title | Cette page n'existe pas | This page does not exist |
| notFound.action | Revenir à l'accueil | Back to home |

### TV and remote

| Key | Français | English |
|---|---|---|
| tv.connectTitle | Connecter ce téléviseur | Connect this TV |
| tv.connectBody | Sur votre téléphone, ouvrez PopCornTV puis saisissez ce code. | On your phone, open PopCornTV and enter this code. |
| tv.codeExpired | Ce code a expiré. | This code has expired. |
| tv.newCode | Nouveau code | New code |
| tv.pairTitle | Utiliser le téléphone comme télécommande | Use your phone as a remote |
| remote.nowPlaying | En cours sur le téléviseur | Now on the TV |
| remote.tvOffline | Le téléviseur ne répond plus. | The TV is not responding. |

### Announcements (live region)

| Key | Français | English |
|---|---|---|
| live.loading | Chargement | Loading |
| live.loaded | {count, plural, one {# titre affiché} other {# titres affichés}} | {count, plural, one {# title shown} other {# titles shown}} |
| live.saved | Enregistré | Saved |
| live.marked | Marqué comme vu | Marked as watched |
| live.playing | Lecture | Playing |
| live.paused | En pause | Paused |
| live.seek | {elapsed} sur {total} | {elapsed} of {total} |
| live.subtitlesOn | Sous-titres activés | Subtitles on |
| live.subtitlesOff | Sous-titres désactivés | Subtitles off |

## Length check

The longest French strings that size a layout: `player.back10` (22 characters, accessible name
only), `player.errorAction` (23, button), `action.restart` (22, button), `empty.catalogViewer`
(two lines at 390 px), `auth.linkExpired` (three lines at 390 px). A button label never wraps: when the French label
does not fit at 390 px, the button takes the full width.

## Out of scope

Administration strings (S16) keep their current English wording until the mockups of #481 draw
that surface; metadata (titles, synopses) comes from TMDB in the profile's language.
