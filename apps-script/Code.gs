/**
 * JobRadar: Gmail reply tracker.
 * Runs once a day in YOUR Google account. It finds replies from employers and updates your
 * applications in JobRadar. Only the sender, subject, sender name and reply type leave Gmail.
 *
 * Setup: fill in the three values below, then choose `setup` in the toolbar and click Run.
 */
var SUPABASE_URL = "https://YOUR-PROJECT.supabase.co";
var SUPABASE_ANON_KEY = "YOUR-ANON-KEY";
var JOBRADAR_TOKEN = "PASTE-YOUR-TOKEN-FROM-SETTINGS";

var SEARCH = "newer_than:3d -from:me -in:chats -category:promotions -category:social";

function setup() {
  ScriptApp.getProjectTriggers().forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger("scan").timeBased().everyDays(1).atHour(5).create();
  // First run looks back further so existing replies get picked up.
  scan("newer_than:60d -from:me -in:chats -category:promotions -category:social");
}

function scan(query) {
  var props = PropertiesService.getUserProperties();
  var done = JSON.parse(props.getProperty("done") || "{}");
  var threads = GmailApp.search(typeof query === "string" ? query : SEARCH, 0, 200);
  var results = [];
  threads.forEach(function (thread) {
    thread.getMessages().forEach(function (msg) {
      var id = msg.getId();
      if (done[id]) return;
      done[id] = Date.now();
      var kind = classifyEmail(msg.getSubject(), msg.getPlainBody());
      if (kind === "other" || kind === "confirmation") return;
      var from = msg.getFrom();                       // e.g. "Acme Talent <jobs@acme.com>"
      var name = from.replace(/<.*>/, "").replace(/"/g, "").trim();
      var res = UrlFetchApp.fetch(SUPABASE_URL + "/rest/v1/rpc/ingest_email_event", {
        method: "post", contentType: "application/json", muteHttpExceptions: true,
        headers: { apikey: SUPABASE_ANON_KEY, Authorization: "Bearer " + SUPABASE_ANON_KEY },
        payload: JSON.stringify({ p_token: JOBRADAR_TOKEN, p_company_hint: name, p_from: from,
                                  p_subject: msg.getSubject(), p_kind: kind, p_received_at: msg.getDate().toISOString() }),
      });
      results.push(kind + " | " + msg.getSubject() + " -> " + res.getResponseCode() + " " + res.getContentText());
    });
  });
  // Forget ids older than 90 days so the property doesn't grow forever.
  var cutoff = Date.now() - 90 * 864e5;
  Object.keys(done).forEach(function (k) { if (done[k] < cutoff) delete done[k]; });
  props.setProperty("done", JSON.stringify(done));
  Logger.log(results.length ? results.join("\n") : "No new employer replies.");
}

// BEGIN classifyEmail
function classifyEmail(subject, body) {
  var t = (String(subject || "") + "\n" + String(body || "").slice(0, 3000)).toLowerCase();
  var rules = [
    ["rejection", /unfortunately|not (be )?moving forward|decided (to )?(move|proceed|go) forward with other|not been selected|will not be (moving|proceeding)|won't be (moving|proceeding)|other candidates whose|regret to inform|position has (now )?been filled|decided not to (move|proceed)|not (able|going) to offer you/],
    ["offer", /pleased to (extend|offer)|offer letter|extend (you )?an offer|formal offer/],
    ["assessment", /take[- ]home|coding (challenge|test|assessment)|technical assessment|online assessment|hackerrank|codility|codesignal|testgorilla|complete (the|this|an|our) assessment/],
    ["interview", /invit\w* (you )?to (an |a )?interview|interview (invitation|invite)|schedule (an |a |your )?(interview|call|time)|next round|onsite interview|final (round|interview)|calendly\.com|goodtime\.io|availability for (an |a )?(interview|call)/],
    ["screen", /recruiter (call|screen|chat)|phone screen|introductory call|initial (call|chat|conversation)|quick chat/],
  ];
  // Plain "we received your application" confirmations aren't stage changes.
  if (/thank(s| you) for (applying|your application)|received your application|application (has been )?received/.test(t)
      && !/unfortunately|interview|assessment|offer letter|regret/.test(t)) return "confirmation";
  for (var i = 0; i < rules.length; i++) if (rules[i][1].test(t)) return rules[i][0];
  return "other";
}
// END classifyEmail
