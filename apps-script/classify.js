// Shared email classifier. Code.gs contains a copy of this function (Apps Script can't import files);
// tests/classify.test.mjs checks that the two copies stay identical.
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
if (typeof module !== "undefined") module.exports = { classifyEmail };
