import QtQuick
import Quickshell
import Quickshell.Io
pragma Singleton

// Shared state for the small Social Person companion cards.
//
// The selected person is *per card*: it lives in that card's own options, so
// two companions can follow different people and every copy of one card keeps
// its choice across wallpapers. This singleton only carries what every card
// shares: the seen timestamps, the live people/sources published by the Social
// hosts, and the picker/profile routing.
Singleton {
    id: root

    readonly property string home: Quickshell.env("HOME")
    readonly property string storePath: root.home + "/.config/quickshell/lucidwidgets/social-companion.json"
    readonly property string contactsPath: root.home + "/.config/quickshell/lucidwidgets/social-contacts.json"

    // Last successful contacts fetch, shared by every live Social card so a
    // new widget can paint the full person list before the service answers.
    property var contacts: ({})
    property double contactsAt: 0
    property bool contactsLoaded: false
    signal contactsUpdated()

    property bool loaded: false
    // person key -> ISO timestamp of the last post the reader has seen
    property var seen: ({})
    // person keys the reader has actually interacted with (opened a profile,
    // selected them, commented). Used to keep public feeds such as Hacker News
    // from filling the picker with strangers.
    property var known: ({})
    // old global selection, only used to seed a card that has no choice yet
    property var legacySelected: null

    // transient, published by the live Social cards
    property var people: []
    property var peopleByHost: ({})
    property var sources: []
    property var hosts: ({})
    property string hostUid: ""
    property string hostScreen: ""
    // companion cards currently live, by card uid: {uid: {screen, updatedAt}}
    property var companions: ({})

    // picker/profile routing
    property bool pickerOpen: false
    property string pickerScreen: ""
    property string pickerHostUid: ""
    property string pickerRequester: ""
    property string pickerSelectedKey: ""
    property bool pickerUnavailable: false
    property string profileHostUid: ""
    property bool profileUnavailable: false

    signal profileRequested(var person, string screen, string hostUid, var fromRect)
    signal pickerOpened(string screen, string hostUid)
    signal personPicked(string requesterUid, var person)
    signal seenUpdated()

    function nowIso(): string {
        return new Date().toISOString();
    }

    function keyOf(person): string {
        if (!person)
            return "";
        var source = String(person.source || "").toLowerCase();
        var id = String(person.id || "").toLowerCase();
        var handle = String(person.handle || "").replace(/^@/, "").toLowerCase();
        var guild = String(person.guild_id || "").toLowerCase();
        return source + ":" + (id !== "" ? id : handle)
            + (guild !== "" ? ":" + guild : "");
    }

    function cleanPerson(value): var {
        if (!value || !value.source)
            return null;
        var source = String(value.source || "");
        var id = String(value.id || "");
        var handle = String(value.handle || "").replace(/^@/, "");
        if (id === "" && handle === "")
            return null;
        var author = value.author || ({});
        var ref = value.ref || ({});
        return {
            "key": root.keyOf({"source": source, "id": id, "handle": handle,
                "guild_id": String(value.guild_id || ref.guild_id || "")}),
            "source": source,
            "id": id,
            "handle": handle,
            "display_name": String(value.display_name || author.display_name || handle || id),
            "avatar_url": String(value.avatar_url || author.avatar_url || ""),
            "profile_url": String(value.profile_url || author.profile_url || ""),
            "account": String(value.account || ref.account || ""),
            "channel_id": String(value.channel_id || ref.channel_id || ""),
            "guild_id": String(value.guild_id || ref.guild_id || ""),
            "group": String(value.group || ""),
            "group_title": String(value.group_title || ""),
            "server": value.server === true,
            "hostUid": String(value.hostUid || ""),
            "latest_at": String(value.latest_at || ""),
            "online": value.online === true,
            "unread": Math.max(0, Number(value.unread || 0)),
            "author": author,
            "ref": ref,
            "latest_item": value.latest_item || null
        };
    }

    function sourceInfo(id): var {
        var wanted = String(id || "");
        for (var i = 0; i < root.sources.length; i++) {
            if (String(root.sources[i].id || "") === wanted)
                return root.sources[i];
        }
        return null;
    }

    // What a card keeps in its own options: enough to draw and reopen the
    // profile, without the whole latest post and its media.
    function slimPerson(person): var {
        if (!person)
            return null;
        return {
            "source": String(person.source || ""),
            "id": String(person.id || ""),
            "handle": String(person.handle || ""),
            "display_name": String(person.display_name || ""),
            "avatar_url": String(person.avatar_url || ""),
            "profile_url": String(person.profile_url || ""),
            "account": String(person.account || ""),
            "channel_id": String(person.channel_id || ""),
            "guild_id": String(person.guild_id || ""),
            "group": String(person.group || ""),
            "group_title": String(person.group_title || ""),
            "server": person.server === true,
            "latest_at": String(person.latest_at || "")
        };
    }

    // The live row for a person, with the host's latest online/unread values.
    function personByKey(key): var {
        var wanted = String(key || "");
        if (wanted === "")
            return null;
        for (var i = 0; i < root.people.length; i++) {
            if (String(root.people[i].key || "") === wanted)
                return root.people[i];
        }
        return null;
    }

    function restore(text): void {
        var value = ({});
        try {
            value = JSON.parse(text || "{}") || ({});
        } catch (error) {
            value = ({});
        }
        var seen = value.seen;
        root.seen = (seen && typeof seen === "object") ? Object.assign({}, seen) : ({});
        var known = value.known;
        root.known = (known && typeof known === "object") ? Object.assign({}, known) : ({});
        root.legacySelected = root.cleanPerson(value.selected);
        root.loaded = true;
    }

    function restoreContacts(text): void {
        var value = ({});
        try {
            value = JSON.parse(text || "{}") || ({});
        } catch (error) {
            value = ({});
        }
        var people = value.people;
        var clean = ({});
        if (people && typeof people === "object") {
            for (var key in people) {
                if (people[key] && (people[key].friend === true
                        || people[key].followed === true))
                    clean[key] = people[key];
            }
        }
        root.contacts = clean;
        root.contactsAt = Number(value.updatedAt || 0);
        root.contactsLoaded = true;
        root.contactsUpdated();
    }

    function saveContacts(people): void {
        root.contacts = (people && typeof people === "object")
            ? Object.assign({}, people) : ({});
        root.contactsAt = Date.now();
        root.contactsLoaded = true;
        contactsFile.setText(JSON.stringify({
            "version": 1,
            "updatedAt": root.contactsAt,
            "people": root.contacts
        }));
        root.contactsUpdated();
    }

    function save(): void {
        if (!root.loaded)
            return ;
        var seen = {};
        var keys = Object.keys(root.seen || {});
        // keep the store bounded
        if (keys.length > 100) {
            keys.sort(function (a, b) {
                return String(root.seen[b] || "").localeCompare(String(root.seen[a] || ""));
            });
            keys = keys.slice(0, 100);
        }
        for (var i = 0; i < keys.length; i++)
            seen[keys[i]] = String(root.seen[keys[i]] || "");
        var known = {};
        var knownKeys = Object.keys(root.known || {});
        if (knownKeys.length > 200) {
            knownKeys.sort(function (a, b) {
                return String(root.known[b] || "").localeCompare(String(root.known[a] || ""));
            });
            knownKeys = knownKeys.slice(0, 200);
        }
        for (var k = 0; k < knownKeys.length; k++)
            known[knownKeys[k]] = String(root.known[knownKeys[k]] || "");
        storeFile.setText(JSON.stringify({
            "version": 3,
            "seen": seen,
            "known": known
        }));
    }

    function markSeenAt(person, iso): void {
        var cleaned = root.cleanPerson(person);
        if (cleaned === null)
            return ;
        root.seen[cleaned.key] = String(iso || root.nowIso());
        root.save();
        root.seenUpdated();
    }

    function markSeen(person): void {
        root.markSeenAt(person, root.nowIso());
    }

    function markKnown(person): void {
        var cleaned = root.cleanPerson(person);
        if (cleaned === null)
            return ;
        root.known[cleaned.key] = root.nowIso();
        root.save();
    }

    function claimHost(uid: string, screen: string): void {
        if (uid === "")
            return ;
        root.hostUid = uid;
        root.hostScreen = String(screen || "");
        var hosts = Object.assign({}, root.hosts);
        hosts[uid] = {"screen": String(screen || ""), "updatedAt": Date.now()};
        root.hosts = hosts;
    }

    function releaseHost(uid: string): void {
        if (uid === "")
            return ;
        var hosts = Object.assign({}, root.hosts);
        delete hosts[uid];
        root.hosts = hosts;
        if (root.hostUid === uid)
            root.hostUid = "";
        if (root.pickerHostUid === uid)
            root.closePicker();
        var byHost = Object.assign({}, root.peopleByHost);
        delete byHost[uid];
        root.peopleByHost = byHost;
        var kept = [];
        for (var i = 0; i < root.people.length; i++) {
            if (String(root.people[i].hostUid || "") !== uid)
                kept.push(root.people[i]);
        }
        root.people = kept;
    }

    function registerCompanion(uid: string, screen: string, live: bool): void {
        if (uid === "")
            return ;
        var next = Object.assign({}, root.companions);
        if (live)
            next[uid] = {"screen": String(screen || ""), "updatedAt": Date.now()};
        else
            delete next[uid];
        root.companions = next;
    }

    function companionOn(screen: string): bool {
        var wanted = String(screen || "");
        var now = Date.now();
        for (var uid in (root.companions || ({}))) {
            var entry = root.companions[uid] || ({});
            if (String(entry.screen || "") === wanted && now - Number(entry.updatedAt || 0) < 180000)
                return true;
        }
        return false;
    }

    function activeHostUid(screen: string): string {
        var wanted = String(screen || "");
        var hosts = root.hosts || ({});
        var now = Date.now();
        if (root.hostUid !== "" && hosts[root.hostUid]
                && String(hosts[root.hostUid].screen || "") === wanted
                && now - Number(hosts[root.hostUid].updatedAt || 0) < 180000)
            return root.hostUid;
        for (var uid in hosts) {
            var host = hosts[uid] || ({});
            if (String(host.screen || "") === wanted && now - Number(host.updatedAt || 0) < 180000)
                return uid;
        }
        return "";
    }

    function requestPicker(screen: string, requesterUid: string, selectedKey: string): void {
        var wanted = String(screen || "");
        var uid = root.activeHostUid(wanted);
        root.pickerScreen = wanted;
        root.pickerHostUid = uid;
        root.pickerRequester = String(requesterUid || "");
        root.pickerSelectedKey = String(selectedKey || "");
        root.pickerOpen = uid !== "";
        root.pickerUnavailable = uid === "";
        if (uid !== "")
            root.pickerOpened(wanted, uid);
    }

    function closePicker(): void {
        root.pickerOpen = false;
        root.pickerUnavailable = false;
    }

    function pick(person): void {
        var cleaned = root.cleanPerson(person);
        if (cleaned === null)
            return ;
        var requester = root.pickerRequester;
        root.closePicker();
        root.markKnown(cleaned);
        // Selecting a person means their current posts are now read; only posts
        // newer than the newest one at selection count as unread.
        root.markSeenAt(cleaned, cleaned.latest_at !== "" ? cleaned.latest_at : root.nowIso());
        root.personPicked(requester, root.slimPerson(cleaned));
    }

    function requestProfile(person, screen: string, fromRect): void {
        var cleaned = root.cleanPerson(person);
        if (cleaned === null)
            return ;
        var wanted = String(screen || "");
        var uid = root.activeHostUid(wanted);
        if (uid === "")
            uid = cleaned.hostUid;
        root.profileHostUid = uid;
        root.profileUnavailable = uid === "";
        if (uid === "") {
            return ;
        }
        root.pickerOpen = false;
        root.markSeen(cleaned);
        root.profileRequested(cleaned, wanted, uid, fromRect || null);
    }

    function publishPeople(uid: string, screen: string, values, sourceValues): void {
        if (uid === "")
            return ;
        var cleaned = [];
        var byKey = ({});
        for (var i = 0; i < (values || []).length; i++) {
            var person = root.cleanPerson(values[i]);
            if (person === null)
                continue;
            person.hostUid = String(person.hostUid || uid);
            var prior = byKey[person.key];
            if (prior && String(prior.latest_at || "") >= String(person.latest_at || ""))
                continue;
            byKey[person.key] = person;
        }
        for (var key in byKey)
            cleaned.push(byKey[key]);
        var byHost = Object.assign({}, root.peopleByHost);
        byHost[uid] = cleaned;
        root.peopleByHost = byHost;
        var merged = ({});
        var now = Date.now();
        for (var hostUid in byHost) {
            var hostInfo = root.hosts[hostUid] || ({});
            if (now - Number(hostInfo.updatedAt || 0) > 180000 && hostUid !== uid)
                continue;
            var rows = byHost[hostUid] || [];
            for (var r = 0; r < rows.length; r++) {
                var row = rows[r];
                if (!row || row.key === "")
                    continue;
                var priorRow = merged[row.key];
                if (priorRow && String(priorRow.latest_at || "") >= String(row.latest_at || ""))
                    continue;
                merged[row.key] = row;
            }
        }
        var allPeople = [];
        for (var personKey in merged)
            allPeople.push(merged[personKey]);
        allPeople.sort(function (a, b) {
            var bySource = String(a.source || "").localeCompare(String(b.source || ""));
            if (bySource !== 0)
                return bySource;
            return String(a.display_name || "").localeCompare(String(b.display_name || ""));
        });
        root.people = allPeople;
        var sourceMap = ({});
        for (var s = 0; s < root.sources.length; s++) {
            if (root.sources[s] && root.sources[s].id)
                sourceMap[String(root.sources[s].id)] = root.sources[s];
        }
        if (Array.isArray(sourceValues)) {
            for (var t = 0; t < sourceValues.length; t++) {
                if (sourceValues[t] && sourceValues[t].id)
                    sourceMap[String(sourceValues[t].id)] = sourceValues[t];
            }
        }
        var allSources = [];
        for (var sourceId in sourceMap)
            allSources.push(sourceMap[sourceId]);
        root.sources = allSources;
        var hosts = Object.assign({}, root.hosts);
        hosts[uid] = {"screen": String(screen || ""), "updatedAt": now};
        root.hosts = hosts;
    }

    FileView {
        id: storeFile

        path: root.storePath
        blockLoading: true
        printErrors: false
        onLoaded: root.restore(text())
        onLoadFailed: root.loaded = true
    }

    FileView {
        id: contactsFile

        path: root.contactsPath
        blockLoading: true
        printErrors: false
        onLoaded: root.restoreContacts(text())
        onLoadFailed: {
            root.contactsLoaded = true;
            root.contactsUpdated();
        }
    }
}
