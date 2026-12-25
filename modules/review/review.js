/* The review queue, the training queue and "Check my answers" on the media page (modules/review; the server part is
   server/__init__.py). Moved out of media.js as it was.

   A classic script in the "after" slot of media.html: it runs after media.js, whose functions and variables it uses by
   name (setBrowseView, closeBrowseView, currentView, BROWSE_VIEWS, openMediaPreview, thumbnailUrlFor), and before
   next-shell.js, which looks for the cards and the sidebar rows that are put into the page here. */

document.getElementById('peopleCard').insertAdjacentHTML('beforebegin', `<div id="reviewCard" class="card media-browser-card" hidden>
      <div class="media-browser-header">
        <h3 style="margin:0">Suggested for deletion</h3>
        <span id="reviewCount" class="media-sort-status"></span>
        <button type="button" id="reviewProfilesBtn" class="btn btn-quiet"
                title="Which account is expected to post what">Profiles</button>
        <button type="button" id="reviewScanBtn" class="btn btn-quiet"
                title="Look at every tagged file again">Rescan</button>
        <button type="button" id="reviewClose" class="btn btn-quiet">Back to files</button>
      </div>
      <!-- Said out loud, on the screen where it matters: this is a proposal
           list and the machine has not touched anything. -->
      <div class="media-search-note">
        Nothing here has been deleted. Each file is a guess that it does not
        match the profile it came from — <b>Keep</b> dismisses it for good,
        <b>Delete</b> moves it to the trash and bans it from coming back.
      </div>
      <div class="review-filter">
        <label for="reviewReason" class="review-filter-label">Rule</label>
        <select id="reviewReason" class="review-filter-select">
          <option value="">All rules</option>
        </select>
      </div>
      <div id="reviewProfiles" class="review-profiles" hidden></div>
      <div id="reviewGrid" class="review-grid"></div>
      <div id="reviewBar" class="training-bar" hidden>
        <span id="reviewSelected" class="training-staged"></span>
        <button type="button" id="reviewSelectAll" class="btn btn-quiet">Select all</button>
        <button type="button" id="reviewKeep" class="btn btn-quiet"
                title="The suggestion was wrong - these do belong">Not a mismatch</button>
        <button type="button" id="reviewKeepAnyway" class="btn btn-quiet"
                title="The suggestion was right, but keep the files anyway">Keep anyway</button>
        <button type="button" id="reviewDelete" class="btn review-del"
                title="Move to the trash and ban them from coming back">Delete selected</button>
      </div>
      <div id="reviewEmpty" class="media-empty" hidden>
        Nothing looks out of place — or the tag pass has not reached enough files yet.
      </div>
    </div>

    <div id="trainingCard" class="card media-browser-card" hidden>
      <div class="media-browser-header">
        <h3 style="margin:0">Training queue</h3>
        <span id="trainingStats" class="media-sort-status"></span>
        <button type="button" id="trainingMoreBtn" class="btn btn-quiet">Another batch</button>
        <a id="trainingExport" class="btn btn-quiet" href="/api/media/labels/export"
           download="media-labels.jsonl" title="Every label so far, as JSON lines">Export</a>
        <button type="button" id="trainingClose" class="btn btn-quiet">Back to files</button>
      </div>
      <!-- The point of this screen, said plainly, because a labeller who does
           not know what is being asked produces labels nobody can use. -->
      <div class="media-search-note">
        <b>One question only:</b> does the big picture look like the
        <b>small ones underneath it</b>? Those are other files from the same
        account, so you never need to know or look up whether it is an artist
        or a cosplayer — if the strip is drawings and the picture is a
        photograph, it does not fit, and the other way round. Food, memes and
        screenshots of text do not fit either account.
        <br>
        It is <b>not</b> “is this the same person” — a cosplayer posting a
        photo of someone else still fits. It is <b>not</b> “is this any good”,
        and <b>not</b> “do I want this file”; keeping something you like is the
        review queue’s <b>Keep anyway</b>. Nothing here is deleted.
        <br>
        If the strip is too mixed to tell, press <b>?</b> — that is a real
        answer and it is left out of the numbers.
        <br>
        The sample is <b>random</b> and you are not told what the rules think,
        on purpose: that is the only way to measure <b>what they miss</b>,
        which the review queue can never show.
      </div>
      <div id="trainingGrid" class="review-grid"></div>
      <div id="trainingBar" class="training-bar" hidden>
        <span id="trainingStaged" class="training-staged"></span>
        <button type="button" id="trainingClear" class="btn btn-quiet">Clear answers</button>
        <button type="button" id="trainingSubmit" class="btn">Submit answers</button>
      </div>
      <div id="trainingEmpty" class="media-empty" hidden>
        Nothing left to sample — every tagged file with an account has been judged.
      </div>
    </div>

    <div id="checkCard" class="card media-browser-card" hidden>
      <div class="media-browser-header">
        <h3 style="margin:0">Check my answers</h3>
        <span id="checkCount" class="media-sort-status"></span>
        <select id="checkVerdict" class="people-show" title="Which answers to look at">
          <option value="disagree">Where we disagreed</option>
          <option value="not_belongs">I said: does not fit</option>
          <option value="belongs">I said: fits</option>
          <option value="unsure">I said: not sure</option>
          <option value="all">Everything I answered</option>
        </select>
        <button type="button" id="checkClose" class="btn btn-quiet">Back to files</button>
      </div>
      <div class="media-search-note">
        <b>Where you and the tagger disagreed</b> — the useful half of this
        screen. Two directions, and they mean opposite things:
        <br>
        <b>The tagger flagged it and you kept it</b> — outlined <b>red</b>, and
        listed first. A rule fired wrongly; these are rare and each one is a
        rule to reconsider.
        <br>
        <b>The tagger missed it</b> — plain outline. You said “does not fit”
        and the rules said nothing. Blind spots, and the pile a learned rule
        would be trained on.
        <br>
        The other filters list your answers back instead, and there an
        <b>amber</b> outline means the consistency checks queried that answer —
        a different question entirely, which is why it is not shown here.
      </div>
      <div id="checkGrid" class="review-grid"></div>
      <div id="checkEmpty" class="media-empty" hidden>Nothing answered that way yet.</div>
    </div>

    `);
document.querySelector('#nxAdminGroup .nx-group-label').insertAdjacentHTML('afterend', `
        <button type="button" class="nx-row" id="reviewBtn" data-nav="review"  title="Files that may not belong to the profile they came from"><svg class="nx-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/></svg><span class="nx-label">Review</span><span id="reviewBadge" class="media-filter-count" hidden>0</span></button>
        <button type="button" class="nx-row" id="trainingBtn" data-nav="training"  title="Judge random files blind, to measure how good the suggestions are"><svg class="nx-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7l1.5 1.5L8 6M4 13l1.5 1.5L8 12M4 19l1.5 1.5L8 18M11 7h9M11 13h9M11 19h9"/></svg><span class="nx-label">Training</span></button>
        <button type="button" class="nx-row" id="checkBtn" data-nav="check"  title="Look back over the answers you gave in the training queue"><svg class="nx-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.7 2.7L16 9.5"/></svg><span class="nx-label">Check</span></button>`);


/* ---------------------------------------------------------------------------
   The review queue
   ---------------------------------------------------------------------------
   A list of PROPOSALS. Nothing on this screen has been deleted and nothing is
   deleted without a click here - see media_review.py, which only ever writes
   rows with state 'pending'.

   Each tile leads with the reason rather than the picture, because the
   question being asked is not "is this a nice photo" but "does the machine
   have a point". Delete wears the danger colour and Keep is the quiet one, so
   the irreversible button is never the one pressed by reflex.
   ------------------------------------------------------------------------ */

let reviewItems = [];
// media_ids picked out for the next action. A queue of 833 is worked in runs,
// so the unit of work is a selection, not a file.
let reviewSelection = new Set();

/* Where the queue got to, for keyset paging. Not an offset: deciding a batch
   removes those rows from `pending`, so the Nth row stops being the row it
   was and an offset would step over exactly as many suggestions as were just
   decided. */
/* THE DECK'S VERDICTS.
   The queue holds files the rules have already proposed for the trash, so
   moving past a card without saying anything CONFIRMS that proposal rather
   than deferring it - which is what makes several cards a second possible,
   because the common case costs one swipe and nothing else. Only the rare
   disagreement costs a press.

   `reviewPassed` holds cards moved past with nothing said. `reviewKept` holds
   the explicit rescues, keyed by media_id: 'keep' (the rule was wrong) or
   'keep_anyway' (the rule was right, keep the file regardless). A card in
   reviewKept is never in reviewPassed.

   Nothing here touches a file. Both are intentions, applied only when the
   person presses Apply - so the standing rule that nothing is deleted without
   a human saying so holds, and so does the weaker one that matters just as
   much: they see a COUNT before it happens. */
let reviewPassed = new Set();
let reviewKept = new Map();
/* Moved past without having been seen - the picture had not decoded, the tab
   was not visible, or it was on screen for less time than a glance takes.
   These are NOT agreements: they are never sent, they stay pending on the
   server, and the deck offers them again. Silence can only mean consent for a
   card that was actually shown. */
let reviewSkipped = new Set();

let reviewCursor = null;      // {score, id} of the last row received
let reviewHasMore = false;
let reviewPending = 0;        // how many the server says are waiting, in total
let reviewLoadingMore = false;

/* Which rule the queue is narrowed to; '' means every rule. Remembered per
   browser, so a phone that was working through sketches comes back to them. */
let reviewReason = (() => {
  try { return localStorage.getItem('mediaReviewReason') || ''; } catch (e) { return ''; }
})();

function reviewReasonQuery() {
  return reviewReason ? `&reason=${encodeURIComponent(reviewReason)}` : '';
}

function renderReasonPicker(data) {
  const sel = document.getElementById('reviewReason');
  if (!sel || !Array.isArray(data.reasons)) return;
  const total = data.reasons.reduce((n, r) => n + r.n, 0);
  const opts = [['', `All rules (${total.toLocaleString('en-GB')})`]];
  for (const r of data.reasons) {
    opts.push([r.reason, `${r.reason} (${r.n.toLocaleString('en-GB')})`]);
  }
  // A rule just worked down to zero stays selected, so the empty queue reads
  // as "done" rather than silently switching to everything.
  if (reviewReason && !data.reasons.some((r) => r.reason === reviewReason)) {
    opts.push([reviewReason, `${reviewReason} (0)`]);
  }
  sel.replaceChildren(...opts.map(([value, label]) => {
    const o = document.createElement('option');
    o.value = value;
    o.textContent = label;
    return o;
  }));
  sel.value = reviewReason;
}

function pickReviewReason(sel) {
  const staged = reviewPassed.size + reviewKept.size;
  if (staged) {
    // Switching reloads the queue and a reload drops answers not yet applied,
    // so this refuses and says what to do instead of asking to throw them away.
    alert(`Apply or undo your ${staged} answer${staged === 1 ? '' : 's'} first.`);
    sel.value = reviewReason;
    return;
  }
  reviewReason = sel.value;
  try { localStorage.setItem('mediaReviewReason', reviewReason); } catch (e) { /* fine */ }
  loadReview();
}

async function loadReview() {
  const grid = document.getElementById('reviewGrid');
  grid.innerHTML = '<div class="media-loading">Loading…</div>';
  reviewCursor = null;
  reviewHasMore = false;
  try {
    const res = await fetch('/api/media/review?limit=200' + reviewReasonQuery());
    const data = res.ok ? await res.json() : { items: [], counts: {} };
    renderReasonPicker(data);
    reviewItems = data.items || [];
    reviewPassed = new Set();
    reviewKept = new Map();
    reviewSkipped = new Set();
    // What is waiting in THIS view: the deck counts against it.
    reviewPending = typeof data.pending_in_view === 'number'
      ? data.pending_in_view : ((data.counts || {}).pending || 0);
    reviewHasMore = !!data.has_more;
    reviewCursor = data.next_id === null || data.next_id === undefined
      ? null : { score: data.next_score, id: data.next_id };
    renderReview(data);
  } catch (e) {
    grid.innerHTML = '<div class="media-empty">Could not load the queue.</div>';
  }
}

/* The next page, APPENDED. Deliberately not a re-render: reviewSelection is
   keyed by media_id and the tiles already on screen carry their own marked
   state, so re-rendering would throw away everything picked so far - which is
   the whole point of a queue you work through in one pass. */
async function loadMoreReview() {
  if (reviewLoadingMore || !reviewHasMore || !reviewCursor) return;
  reviewLoadingMore = true;
  deckEndCard('review', 'Loading more…');
  try {
    const res = await fetch('/api/media/review?limit=200' + reviewReasonQuery()
      + `&after_score=${encodeURIComponent(reviewCursor.score)}`
      + `&after_id=${encodeURIComponent(reviewCursor.id)}`);
    const data = res.ok ? await res.json() : { items: [] };
    const fresh = data.items || [];
    const grid = document.getElementById('reviewGrid');
    const end = grid.querySelector('.deck-end');
    for (const item of fresh) {
      const tile = reviewTile(item);
      if (end) grid.insertBefore(tile, end);
      else grid.appendChild(tile);
      reviewItems.push(item);
    }
    reviewHasMore = !!data.has_more && fresh.length > 0;
    reviewCursor = data.next_id === null || data.next_id === undefined
      ? null : { score: data.next_score, id: data.next_id };
    syncReviewBar();
  } catch (e) {
    // A failed page must not look like the end of the queue.
    deckEndCard('review', 'Could not load more — scroll up and try again.');
    reviewLoadingMore = false;
    return;
  }
  reviewLoadingMore = false;
  refreshDeckEnd('review');
}

function renderReview(data) {
  const grid = document.getElementById('reviewGrid');
  grid.innerHTML = '';
  reviewSelection = new Set();
  for (const item of reviewItems) grid.appendChild(reviewTile(item));
  syncReviewBar();
  // The tiles are new nodes, so the deck's per-tile chrome has to be rebuilt
  // over them; the ANSWERS are not, because they live in the Set.
  if (deckActive) { rebuildDeckChrome('review'); }

  const counts = data.counts || {};
  document.getElementById('reviewCount').textContent =
    `${(counts.pending || 0).toLocaleString('en-GB')} to review · `
    + `${(counts.kept || 0).toLocaleString('en-GB')} kept · `
    + `${(counts.deleted || 0).toLocaleString('en-GB')} deleted`
    + reviewAccuracy(data.stats);
  document.getElementById('reviewEmpty').hidden = reviewItems.length > 0;
  setReviewBadge(counts.pending || 0);
}

/* How often a suggestion turns out to be a real mismatch - counting the ones
   kept anyway as correct, because they were. Silent until there is enough to
   be worth reading: a percentage from three decisions is noise wearing a
   number's clothes. */
function reviewAccuracy(stats) {
  if (!stats || stats.review_precision === null
      || (stats.review_precision_n || 0) < 10) return '';
  const kept = stats.kept_anyway
    ? `, ${stats.kept_anyway} kept anyway` : '';
  return ` · right ${Math.round(stats.review_precision * 100)}% of the time`
    + ` (n=${stats.review_precision_n}${kept})`;
}

function setReviewBadge(n) {
  const badge = document.getElementById('reviewBadge');
  if (!badge) return;
  badge.textContent = String(n);
  badge.hidden = !n;
}

function reviewTile(item) {
  const tile = document.createElement('div');
  tile.className = 'review-tile';
  tile.dataset.id = item.media_id;

  const shot = document.createElement('div');
  shot.className = 'review-shot';
  const img = document.createElement('img');
  img.loading = 'lazy';
  img.alt = '';
  img.src = thumbnailUrlFor(item);
  img.addEventListener('error', () => {
    // NOT textContent: it wipes every child, including the zoom button added
    // just below - so a card whose thumbnail 404s became a card that could
    // not be inspected at all, only agreed with. Those are
    // disproportionately the odd formats a shape-based rule misflags in the
    // first place, which is exactly the set worth looking at.
    img.remove();
    tile.dataset.shotFailed = '1';
    const ph = document.createElement('div');
    ph.className = 'review-shot-failed';
    ph.textContent = '🖼';
    shot.insertBefore(ph, shot.firstChild);
  }, { once: true });
  shot.appendChild(img);
  // Selection is handled once, on the tile - the click bubbles up from the
  // picture. Binding it here AND on the tile toggled twice for every click on
  // the image, so the picture, which is the obvious target, did nothing at all.
  const zoom = document.createElement('button');
  zoom.type = 'button';
  zoom.className = 'review-zoom';
  zoom.textContent = '\u2922';
  zoom.title = 'Look at it properly';
  zoom.addEventListener('click', (ev) => {
    ev.stopPropagation();
    openMediaPreview(item, reviewItems);
  });
  shot.appendChild(zoom);

  const body = document.createElement('div');
  body.className = 'review-body';
  const reason = document.createElement('div');
  reason.className = 'review-reason';
  reason.textContent = item.reason;
  const detail = document.createElement('div');
  detail.className = 'review-detail';
  detail.textContent = item.detail || '';
  detail.title = item.detail || '';
  const where = document.createElement('div');
  where.className = 'review-where';
  where.textContent = item.profile || item.path;
  where.title = item.path;
  body.append(reason, detail, where);

  // Only the DISAGREEMENTS need a press. Swiping on agrees with the queue, so
  // these two are the exceptions - a rescue because the rule was wrong, and a
  // rescue because it was right but the file is wanted anyway. Measured
  // review-queue precision is 0.941, so roughly one card in seventeen needs
  // one of these and the other sixteen need nothing at all.
  const acts = document.createElement('div');
  acts.className = 'review-acts';
  for (const [label, verdict, title] of [
    ['Not a mismatch', 'keep',
     'The suggestion was wrong - this does belong here'],
    ['Keep anyway', 'keep_anyway',
     'The suggestion was right, but keep the file'],
  ]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-quiet';
    b.dataset.verdict = verdict;
    b.textContent = label;
    b.title = title;
    b.addEventListener('click', (ev) => {
      ev.stopPropagation();
      setReviewVerdict(item, verdict, tile);
    });
    acts.appendChild(b);
  }
  // No zoom button here: .review-shot already carries one (.review-zoom), and
  // adding a second put two identical controls on every card.

  tile.append(shot, body, acts);
  tile.addEventListener('click', () => {
    // In the deck the card is not the checkbox - see the row above.
    if (deckActive) return;
    toggleReviewPick(item, tile);
  });
  return tile;
}

function toggleReviewPick(item, tile) {
  if (reviewSelection.has(item.media_id)) reviewSelection.delete(item.media_id);
  else reviewSelection.add(item.media_id);
  const picked = reviewSelection.has(item.media_id);
  tile.classList.toggle('is-picked', picked);
  if (deckActive) { deckStamp(tile, picked ? 'picked' : null, 'Marked'); }
  syncReviewBar();
}

function syncReviewBar() {
  const bar = document.getElementById('reviewBar');
  if (!bar) return;
  bar.hidden = reviewItems.length === 0;
  if (deckActive) return syncReviewDeckBar();

  const n = reviewSelection.size;
  document.getElementById('reviewSelected').textContent = n
    ? `${n} selected of ${reviewItems.length}`
    : `Pick the ones that are wrong — ${reviewItems.length} to go`;
  for (const id of ['reviewKeep', 'reviewKeepAnyway', 'reviewDelete']) {
    const b = document.getElementById(id);
    if (b) b.disabled = n === 0;
  }
  const all = document.getElementById('reviewSelectAll');
  if (all) all.textContent = n === reviewItems.length && n ? 'Clear selection' : 'Select all';
}

/* The deck's bar is a different thing from the grid's: the grid acts on a
   SELECTION, the deck acts on everything decided so far. The count is on
   screen the whole time on purpose - the number of files about to go must
   never first appear in the confirmation dialog. */
function syncReviewDeckBar() {
  const discard = reviewPassed.size;
  const kept = reviewKept.size;
  const skipped = reviewSkipped.size;
  const seen = discard + kept;
  // Same reasoning as the counter: count down the queue, not the page. "to go"
  // used to jump by 200 whenever the next page landed.
  const known = Math.max(reviewItems.length, reviewPending || 0);
  const rest = Math.max(0, known - seen - skipped);
  document.getElementById('reviewSelected').textContent = seen || skipped
    ? `${discard} to discard · ${kept} kept`
      + (skipped ? ` · ${skipped} went by too fast` : '')
      + ` · ${rest} to go`
    : `Swipe on to agree — ${reviewItems.length} loaded`;
  const all = document.getElementById('reviewSelectAll');
  if (all) { all.textContent = 'Undo all'; all.disabled = seen + skipped === 0; }
  const del = document.getElementById('reviewDelete');
  if (del) {
    del.textContent = discard ? `Apply — discard ${discard}` : 'Apply';
    del.disabled = seen === 0;
  }
  // The grid's two rescue buttons act on a selection that the deck does not
  // have; the per-card buttons replaced them.
  for (const id of ['reviewKeep', 'reviewKeepAnyway']) {
    const b = document.getElementById(id);
    if (b) b.hidden = true;
  }
}

function toggleSelectAllReview() {
  const everything = reviewSelection.size !== reviewItems.length;
  reviewSelection = new Set(everything ? reviewItems.map((i) => i.media_id) : []);
  document.querySelectorAll('#reviewGrid .review-tile:not(.deck-end)').forEach((t) => {
    t.classList.toggle('is-picked', everything);
  });
  syncReviewBar();
}

/* One question for the whole batch. Deleting is the irreversible-looking act -
   the files go to the trash, but the ban that stops them being downloaded
   again is the part worth confirming - and asking once for forty files is a
   question; asking forty times is an obstacle. */
/* Send everything decided in this pass: the agreed discards and the rescues,
   each as its own call because they are different decisions. Nothing before
   this point has touched a file. */
async function applyReviewDeck() {
  const discard = [...reviewPassed];
  const keeps = [...reviewKept].filter(([, v]) => v === 'keep').map(([id]) => id);
  const anyway = [...reviewKept].filter(([, v]) => v === 'keep_anyway').map(([id]) => id);
  if (!discard.length && !keeps.length && !anyway.length) return;

  const parts = [];
  if (discard.length) parts.push(`move ${discard.length} file(s) to the trash`);
  if (keeps.length) parts.push(`keep ${keeps.length} (the suggestion was wrong)`);
  if (anyway.length) parts.push(`keep ${anyway.length} anyway`);
  // The count is already on the bar; this repeats it because trashing is the
  // one thing here that a person would want to have been asked about.
  if (!confirm(`Apply this pass?\n\n` + parts.join('\n')
               + (discard.length
                  ? '\n\nThey go to the library trash on disk. There is no'
                    + ' restore screen yet, so getting one back needs a hand.'
                  : ''))) {
    return;
  }
  // Rescues first. If the run dies half way, the files that were SAVED are
  // already saved and the rest simply stay in the queue to be seen again -
  // the failure mode leans towards keeping things.
  if (keeps.length) await decideReview(keeps, 'keep');
  if (anyway.length) await decideReview(anyway, 'keep_anyway');
  if (discard.length) await decideReview(discard, 'delete');
  reviewPassed = new Set();
  reviewKept = new Map();
  reviewSkipped = new Set();
  // Back to the first of whatever is left - identity AND position, through
  // the one function that sets both. Rebuild the furniture first so the tile
  // list is the post-removal one.
  syncReviewBar();
  rebuildDeckChrome('review');
  const grid = document.getElementById('reviewGrid');
  const first = grid && grid.querySelector('.review-tile:not(.deck-end)');
  if (first) deckGoTo(grid, first);
  else if (grid) grid.scrollTop = 0;
}

function undoReviewDeck() {
  if (reviewPassed.size + reviewKept.size + reviewSkipped.size === 0) return;
  reviewPassed = new Set();
  reviewKept = new Map();
  reviewSkipped = new Set();
  document.querySelectorAll('#reviewGrid .review-tile').forEach((tile) => {
    tile.classList.remove('is-picked');
    tile.querySelectorAll('.review-acts button[data-verdict]').forEach((b) => {
      b.classList.remove('is-chosen');
      b.setAttribute('aria-pressed', 'false');
    });
    deckStamp(tile, null);
  });
  syncReviewBar();
}

async function applyReviewSelection(decision) {
  let ids = [...reviewSelection];
  if (!ids.length) return;
  if (decision === 'delete') {
    // An explicit rescue outranks a bulk selection. The grid's buttons act on
    // reviewSelection and know nothing about the deck's per-card verdicts, so
    // without this a file rescued on the phone and then caught by "Delete
    // selected" on the desktop would be trashed despite having been saved.
    const rescued = ids.filter((id) => reviewKept.has(id));
    if (rescued.length) {
      ids = ids.filter((id) => !reviewKept.has(id));
      if (!ids.length) {
        alert(`Those ${rescued.length} are marked to keep. Clear the keep first.`);
        return;
      }
    }
  }
  if (decision === 'delete'
      && !confirm(`Move ${ids.length} file(s) to the trash and ban them from `
                  + 'being downloaded again?')) return;
  await decideReview(ids, decision);
}

/* decision: 'keep' (the suggestion was wrong), 'keep_anyway' (it was right and
   the file is wanted regardless) or 'delete'. The two keeps look identical to
   the file and opposite to the statistics - see label_stats. */
async function decideReview(ids, decision) {
  const res = await fetch('/api/media/review/decide', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ media_ids: ids, decision, mode: 'ban' }),
  });
  if (!res.ok) { alert('That did not go through.'); return; }
  // Removed from the DOM rather than reloading the queue: a reload would
  // reflow every tile under the pointer and you would lose your place in a
  // list you are working through one item at a time.
  for (const id of ids) {
    const el = document.querySelector(`#reviewGrid .review-tile[data-id="${id}"]`);
    if (el) el.remove();
    reviewSelection.delete(id);
  }
  reviewItems = reviewItems.filter((i) => !ids.includes(i.media_id));
  document.getElementById('reviewEmpty').hidden = reviewItems.length > 0;
  syncReviewBar();
  refreshReviewCount();
}

async function refreshReviewCount() {
  try {
    const res = await fetch('/api/media/review?limit=1');
    if (!res.ok) return;
    const data = await res.json();
    const counts = data.counts || {};
    setReviewBadge(counts.pending || 0);
    document.getElementById('reviewCount').textContent =
      `${(counts.pending || 0).toLocaleString('en-GB')} to review · `
      + `${(counts.kept || 0).toLocaleString('en-GB')} kept · `
      + `${(counts.deleted || 0).toLocaleString('en-GB')} deleted`
      + reviewAccuracy(data.stats);
  } catch (e) { /* the badge is not worth an error */ }
}

async function rescanReview(btn) {
  btn.disabled = true;
  const was = btn.textContent;
  btn.textContent = 'Scanning…';
  try {
    const res = await fetch('/api/media/review/scan', { method: 'POST' });
    if (!res.ok) throw new Error(res.status);
    await loadReview();
  } catch (e) {
    alert('The scan did not finish.');
  } finally {
    btn.disabled = false;
    btn.textContent = was;
  }
}

/* Profiles: what each account is expected to post. The measured shape is
   shown next to the mark so the choice is informed - and so a mark that
   contradicts the files is visible as such rather than silently overriding
   them. */
async function toggleProfiles() {
  const box = document.getElementById('reviewProfiles');
  if (!box.hidden) { box.hidden = true; return; }
  box.hidden = false;
  box.innerHTML = '<div class="media-loading">Loading…</div>';
  let items = [];
  try {
    const res = await fetch('/api/media/profiles');
    if (res.ok) items = (await res.json()).items || [];
  } catch (e) { /* below */ }
  box.innerHTML = '';
  if (!items.length) {
    box.innerHTML = '<div class="media-empty">No accounts measured yet.</div>';
    return;
  }
  for (const p of items) box.appendChild(profileRow(p));
}

function profileRow(p) {
  const row = document.createElement('div');
  row.className = 'review-prof-row';

  const handle = document.createElement('div');
  handle.className = 'review-prof-handle';
  handle.textContent = p.handle;
  handle.title = `${p.source}/${p.handle}`;

  const files = document.createElement('div');
  files.className = 'review-prof-num';
  files.textContent = `${p.files} files`;

  const share = document.createElement('div');
  share.className = 'review-prof-num';
  share.textContent = `${Math.round(p.photo_share * 100)}% photo`;
  share.title = 'Share of this account\'s tagged files that look photographic';

  const sel = document.createElement('select');
  for (const [value, label] of [['', p.measured ? `auto (${p.measured})` : 'auto'],
                                ['cosplayer', 'cosplayer'],
                                ['anime', 'anime'],
                                ['mixed', 'mixed (never suggest)']]) {
    const opt = document.createElement('option');
    opt.value = value;
    opt.textContent = label;
    sel.appendChild(opt);
  }
  sel.value = p.mark || '';

  const save = async (body) => {
    const res = await fetch(`/api/media/profiles/${encodeURIComponent(p.source)}/`
                + encodeURIComponent(p.handle), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    return res.ok ? res.json() : null;
  };

  sel.addEventListener('change', async () => {
    // Only the kind is sent, so the sketch permission is left as it was.
    const out = await save({ kind: sel.value });
    p.mark = (out && out.kind) || null;
  });

  /* What this account is excused from. Some artists publish rough
     black-and-white work on purpose; some accounts exist to post captioned
     game-render memes. In each case the picture is exactly what the rule fires
     on and exactly what the account is for, and no tag separates "posted
     deliberately" from "escaped" - only a person can say, per account. */
  const exempt = new Set(p.exempt || []);
  const boxes = document.createElement('div');
  boxes.className = 'review-prof-exempt';
  for (const [key, label, why] of [
    ['sketch', 'sketches', 'Rough black-and-white work is this artist\u2019s output'],
    ['meme', 'memes', 'This account posts anime and game-render memes on purpose'
      + ' - photo memes are still suggested'],
    ['screenshot', 'screenshots', 'This account posts game captures on purpose'],
  ]) {
    const wrap = document.createElement('label');
    wrap.title = why;
    const box = document.createElement('input');
    box.type = 'checkbox';
    box.checked = exempt.has(key);
    box.addEventListener('change', async () => {
      box.disabled = true;
      // The whole set is sent, so the server never has to merge - and a
      // half-applied set is not a state this can end up in.
      const next = new Set(exempt);
      if (box.checked) next.add(key); else next.delete(key);
      const out = await save({ exempt: [...next] });
      box.disabled = false;
      if (!out) { box.checked = !box.checked; return; }   // put it back
      exempt.clear();
      for (const k of out.exempt || []) exempt.add(k);
      p.exempt = [...exempt];
      box.checked = exempt.has(key);
    });
    wrap.append(box, document.createTextNode(' ' + label));
    boxes.appendChild(wrap);
  }

  row.append(handle, files, share, sel, boxes);
  return row;
}

/* ---------------------------------------------------------------------------
   Deck mode - the two queues on a phone
   ---------------------------------------------------------------------------
   One card per screen, scrolled vertically. The movement is the BROWSER's:
   .review-grid.is-deck is a scroll-snap container and each tile is a snap
   point, so "next", "previous" and the inertia between them are native, and
   going back to change an answer is just scrolling up. The cards are never
   re-rendered, which is what makes that safe - a staged answer lives in the
   same Map it always did and the tile that shows it is the same node.

   Deliberately NOT a swipe-to-answer deck. A two-direction flick expresses two
   answers and the training queue has three; "?" being harder to reach than the
   other two would bias the dataset silently, which is the one failure this
   screen cannot afford. Every answer is a button, in the same place on every
   card, and the queue is moved by scrolling.
   --------------------------------------------------------------------------- */

const DECK_MAX_WIDTH = 760;
let deckActive = false;

/* A swipe has to be far enough to be meant, and quick enough to be a flick
   rather than a slow drag while reading. Below the distance nothing happens at
   all: the deck never moves part of a card, because a half-moved card is what
   makes a feed feel like it is slipping. */
const DECK_SWIPE_MIN_PX = 48;
const DECK_SWIPE_MAX_MS = 900;
// Under this, the gesture was a tap and the button underneath should get it.
const DECK_TAP_SLOP_PX = 10;
// A card has to have been on screen at least this long to count as looked at.
// A saccade plus a fixation is around 200ms; below this there was no fixation
// at all. It is a floor on the SWIPE, not a timer - nothing fires when it
// elapses, and a card that misses it is skipped rather than agreed to.
const DECK_MIN_DWELL_MS = 150;
// One card per gesture on the keyboard, matching the wheel.
const DECK_KEY_LOCK_MS = 350;

function deckShouldBeOn() {
  try {
    return window.matchMedia(`(max-width: ${DECK_MAX_WIDTH}px)`).matches;
  } catch (e) {
    return false;
  }
}

/* Turn deck mode on or off for whichever queue is open. Called on entering a
   view and on resize/orientation change; it only ever adds or removes classes
   and one floating control, so it can run as often as it likes and can never
   cost a staged answer. */
function syncDeckMode() {
  deckActive = deckShouldBeOn();
  for (const view of ['review', 'training']) {
    const card = document.getElementById(BROWSE_VIEWS[view].card);
    const grid = document.getElementById(view === 'review' ? 'reviewGrid' : 'trainingGrid');
    if (!card || !grid) continue;
    const on = deckActive && currentView === view;
    card.classList.toggle('is-deck', on);
    grid.classList.toggle('is-deck', on);
    if (on) rebuildDeckChrome(view);
    else card.querySelectorAll('.deck-close, .deck-progress').forEach((el) => el.remove());
  }
}

/* The close button and the position counter. Built once per activation and
   removed when deck mode ends, rather than living in the markup hidden: they
   are meaningless outside the deck and a hidden control that a class can
   accidentally reveal is a bug this project has already had. */
function deckChrome(card, grid, view) {
  if (!card.querySelector('.deck-close')) {
    const x = document.createElement('button');
    x.type = 'button';
    x.className = 'deck-close';
    x.textContent = '\u2715';
    x.title = 'Back to files';
    x.setAttribute('aria-label', 'Close');
    // The same exit the header button uses, so leaving the deck and leaving
    // the view are one thing and the history entry is handled in one place.
    x.addEventListener('click', closeBrowseView);
    card.appendChild(x);
  }
  if (!card.querySelector('.deck-progress')) {
    const p = document.createElement('div');
    p.className = 'deck-progress';
    card.appendChild(p);
  }
  // The counter is written by deckStep, from the same node the decisions are
  // attached to. It used to come from an IntersectionObserver - a SECOND
  // answer to "which card is current", and a second answer is how the first
  // one gets to be wrong without anything on screen disagreeing.
  const tiles = [...grid.querySelectorAll('.review-tile')];
  if (!grid._deckCurrent || tiles.indexOf(grid._deckCurrent) < 0) {
    // The card it was on is gone - decided, or the queue reloaded underneath.
    grid._deckCurrent = tiles[0] || null;
    grid._deckSince = performance.now();
    deckAlign(grid);
  }
  deckPrefetch(tiles, tiles.indexOf(grid._deckCurrent));
  deckProgress(grid, tiles, Math.max(0, tiles.indexOf(grid._deckCurrent)));
}

/* Move the deck by whole cards. The ONLY thing that moves it: the gesture
   handlers below choose a direction and call this, so every movement is
   exactly one card however hard the swipe was. */
function deckStep(grid, delta) {
  // The listeners are bound once and never removed, so a deck that has been
  // switched off (a phone turned to landscape past 760px, a window widened)
  // would otherwise still be stepping and staging on every wheel notch while
  // the view is an ordinary grid.
  if (!grid.classList.contains('is-deck')) return;

  const tiles = [...grid.querySelectorAll('.review-tile')];
  if (!tiles.length) return;

  /* IDENTITY IS A NODE, NEVER AN INDEX COMPUTED FROM scrollTop.
     The old form read `Math.round(scrollTop / clientHeight)` and parked at
     `next * clientHeight`. clientHeight is an integer by specification; the
     card's real height is the fractional used height of a flex child. So the
     arithmetic stayed perfectly self-consistent - round(next*h/h) is always
     next - while the PICTURE slid a fraction of a pixel per step against the
     index, and the error accumulated with every swipe and was never
     re-anchored. Nothing on screen could contradict it, which is exactly why
     it was reported as a label bug: the words belonged to the card the code
     thought it was on, and the image belonged to the one it was actually
     showing. Past about a third of a card, a rescue press saves the wrong
     file. A node cannot drift, and it also survives a page being appended. */
  let cur = grid._deckCurrent;
  let nowIdx = cur ? tiles.indexOf(cur) : -1;
  if (nowIdx < 0) { cur = tiles[0]; nowIdx = 0; }
  const nextIdx = Math.max(0, Math.min(tiles.length - 1, nowIdx + delta));

  // Ask for the next page before the early return: sitting on the last loaded
  // card is when more is most wanted, and it is also when the step is a no-op.
  if (grid.id === 'reviewGrid' && Math.max(nowIdx, nextIdx) >= tiles.length - 3) {
    loadMoreReview();
  }
  if (nextIdx === nowIdx) return;

  // Agreement is recorded for the card being LEFT, and only going FORWARD.
  // Going back is the correcting gesture and must never add agreements.
  if (grid.id === 'reviewGrid' && delta > 0) markPassed(grid, cur);

  const target = tiles[nextIdx];
  grid._deckCurrent = target;
  grid._deckSince = performance.now();
  deckPrefetch(tiles, nextIdx);

  deckAlign(grid);
  deckProgress(grid, tiles, nextIdx);
}

/* Put the current card exactly at the top, measured from the real geometry.
   Every movement goes through here, so a rounding error can never accumulate:
   each call re-anchors on where the card actually is rather than on where a
   multiplication says it should be. No scroll-behavior in the CSS either,
   because a smooth scroll is animated by requestAnimationFrame and does not
   run in a backgrounded tab - measured, the deck stayed at 0 for ever. */
function deckAlign(grid) {
  const cur = grid && grid._deckCurrent;
  if (!cur || !grid.clientHeight) return;
  const delta = cur.getBoundingClientRect().top - grid.getBoundingClientRect().top;
  if (Math.abs(delta) > 0.5) grid.scrollTop += delta;
}

/* Move the deck to a card, identity and position together.

   Setting scrollTop on its own is not enough now that the current card is a
   NODE: after applying a pass, decideReview removes the decided tiles, and any
   card that was NOT decided - a rescue, a skip, or simply the one you were
   standing on - survives. The deck went on pointing at that surviving node
   while the scroll had been sent to the top, so the next movement jumped to
   wherever that node now sat. That is how applying landed on card 210 instead
   of card 1. */
function deckGoTo(grid, tile) {
  if (!grid || !tile) return;
  grid._deckCurrent = tile;
  grid._deckSince = performance.now();
  deckAlign(grid);
  const tiles = [...grid.querySelectorAll('.review-tile')];
  deckPrefetch(tiles, tiles.indexOf(tile));
  deckProgress(grid, tiles, Math.max(0, tiles.indexOf(tile)));
}

/* The position counter, written by the thing that moves the deck. It used to
   come from an IntersectionObserver, which is a SECOND answer to "which card
   is current" - and a second answer is how the first one gets to be wrong
   without anything noticing. */
function deckProgress(grid, tiles, index) {
  const card = grid.closest('.media-browser-card');
  const el = card && card.querySelector('.deck-progress');
  if (!el) return;
  const real = tiles.filter((t) => !t.classList.contains('deck-end'));
  const pos = real.indexOf(tiles[index]);
  /* The denominator is the QUEUE, not what happens to be loaded.

     Pages of 200 arrive as you approach the end, so a counter reading
     "400 / 400" became "400 / 600" the moment one landed. Nothing had moved
     and nothing had been staged - the total had simply grown - but a number
     that leaps by 200 mid-swipe reads as the deck having lost your place, and
     there is no way to tell it apart from a real jump by looking. The pending
     count from the server does not move while a pass is being worked. */
  const total = (grid.id === 'reviewGrid' && reviewPending > real.length)
    ? reviewPending : real.length;
  el.textContent = pos >= 0
    ? `${(pos + 1).toLocaleString('en-GB')} / ${total.toLocaleString('en-GB')}`
    : `${real.length.toLocaleString('en-GB')} done`;
}

/* Two cards ahead, so the picture is usually decoded before it is judged.
   Bounded at two: the thumbnail endpoint GENERATES thumbnails, video ones with
   ffmpeg, so an unbounded prefetch is a way to flatten the server from a
   phone. */
function deckPrefetch(tiles, index) {
  for (let i = index + 1; i <= index + 2 && i < tiles.length; i++) {
    const img = tiles[i] && tiles[i].querySelector('.review-shot img');
    if (img && img.loading === 'lazy') img.loading = 'eager';
  }
}


/* The card at `index` has been moved past with nothing said about it, so the
   proposal to discard it stands. An explicit rescue always wins - pressing a
   button and then swiping on must not undo the press. */
function markPassed(grid, tile) {
  if (!tile || tile.classList.contains('deck-end')) return;
  const id = Number(tile.dataset.id);
  if (!id || reviewKept.has(id)) return;      // an explicit rescue always wins

  /* SEEN, or it is not agreement. Three conjuncts, all synchronous and none
     depending on paint:
       - the picture actually decoded. An undecoded <img> over a dark card is
         indistinguishable from a dark photograph, and thumbnails here are
         lazy AND generated on demand, so on a cold cache a fast pass would be
         judging grey boxes.
       - the tab was visible. A held key or a stray wheel in a background tab
         is not a look.
       - it was on screen for at least a glance.
     A card failing any of them is SKIPPED: left pending, counted separately,
     and offered again. It is self-healing - swipe back, look, swipe on. */
  const img = tile.querySelector('.review-shot img');
  const decoded = tile.dataset.shotFailed !== '1'
    && !!img && img.complete && img.naturalWidth > 0;
  const visible = document.visibilityState === 'visible';
  const dwell = performance.now() - (grid._deckSince || 0);

  if (!decoded || !visible || dwell < DECK_MIN_DWELL_MS) {
    reviewPassed.delete(id);
    reviewSkipped.add(id);
    deckStamp(tile, 'skipped', 'Not looked at \u2014 still pending');
    syncReviewBar();
    return;
  }
  reviewSkipped.delete(id);
  reviewPassed.add(id);
  deckStamp(tile, 'discard', 'Discard');
  syncReviewBar();
}


/* An explicit rescue, or undoing one. Pressing the same verdict again returns
   the card to the default - which here means the discard stands, because that
   is what the queue is for. */
function setReviewVerdict(item, verdict, tile) {
  const id = item.media_id;
  if (reviewKept.get(id) === verdict) reviewKept.delete(id);
  else reviewKept.set(id, verdict);
  const chosen = reviewKept.get(id) || null;
  if (chosen) reviewPassed.delete(id);
  else reviewPassed.add(id);              // back to agreeing with the queue
  tile.querySelectorAll('.review-acts button[data-verdict]').forEach((b) => {
    const on = b.dataset.verdict === chosen;
    b.classList.toggle('is-chosen', on);
    b.setAttribute('aria-pressed', String(on));
  });
  // NOT is-picked: that is the grid's selection affordance and paints a huge
  // tick across the picture, which means "selected for the bulk action" and
  // not "this one is being discarded". In the deck the stamp says it.
  deckStamp(tile, chosen || 'discard',
            { keep: 'Not a mismatch', keep_anyway: 'Keep anyway' }[chosen] || 'Discard');
  syncReviewBar();
}

/* One swipe, one card. Bound once per grid.

   Pointer events rather than touch events so the same code answers a mouse
   drag, which is also how the harness drives it - there is no touch hardware
   in the test browser and a touch-only implementation could not be tested at
   all. */
function deckGestures(grid) {
  if (grid._deckGestures) return;
  grid._deckGestures = true;

  let startY = null, startX = 0, startT = 0, moved = false;
  let swipeCommitted = false;

  grid.addEventListener('pointerdown', (e) => {
    startY = e.clientY; startX = e.clientX; startT = e.timeStamp; moved = false;
    swipeCommitted = false;          // a new gesture, so nothing is owed
  });
  grid.addEventListener('pointermove', (e) => {
    if (startY === null) return;
    if (Math.abs(e.clientY - startY) > DECK_TAP_SLOP_PX
        || Math.abs(e.clientX - startX) > DECK_TAP_SLOP_PX) moved = true;
  });
  const finish = (e) => {
    if (startY === null) return;
    const dy = e.clientY - startY;
    const dx = e.clientX - startX;
    const dt = e.timeStamp - startT;
    startY = null;
    // Mostly sideways is not a card change - it may be the platform's back
    // gesture, and stealing it would make the deck a trap.
    if (Math.abs(dy) < DECK_SWIPE_MIN_PX || Math.abs(dy) <= Math.abs(dx)) return;
    if (dt > DECK_SWIPE_MAX_MS) return;
    // Finger up = the next card comes up from below, which is the direction
    // every feed on the phone already uses.
    deckStep(grid, dy < 0 ? 1 : -1);
    // The browser may still synthesise a click from this gesture, and the
    // answer buttons sit at the bottom of the card exactly where a thumb
    // starts a swipe. Observed on a real phone: swiping back from a card
    // pressed "Keep anyway" on the way past.
    swipeCommitted = true;
  };
  grid.addEventListener('pointerup', finish);
  grid.addEventListener('pointercancel', () => { startY = null; });

  /* A swipe that happens to begin on an answer button must not also press it.
     Capture phase, so it is decided before the button's own handler runs -
     otherwise a scroll from the bottom of a card silently records a verdict. */
  grid.addEventListener('click', (e) => {
    if (!swipeCommitted) return;
    // detail > 0 means a real pointer produced this click. A click from the
    // keyboard (Enter on a focused button) reports detail 0, so it is never
    // swallowed - which is why this is not simply time-bounded. The earlier
    // 400ms window was the bug: a phone can deliver the compatibility click
    // later than that, and then the swipe pressed the button after all.
    if (e.detail === 0) return;
    swipeCommitted = false;
    e.stopPropagation();
    e.preventDefault();
  }, true);

  // A wheel notch is the same discrete step, so the deck is usable on a
  // desktop with a narrow window and testable without synthesising touches.
  let wheelLock = 0;
  grid.addEventListener('wheel', (e) => {
    if (Math.abs(e.deltaY) < 4) return;
    if (e.timeStamp - wheelLock < 350) return;      // one card per gesture
    wheelLock = e.timeStamp;
    deckStep(grid, e.deltaY > 0 ? 1 : -1);
  }, { passive: true });

  let keyLock = 0;
  grid.addEventListener('keydown', (e) => {
    // PageDown and PageUp are gone on purpose: a key that means "page" in every
    // other context must not cast a discard vote on one card.
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    // A held arrow repeats at the OS rate - 25 to 30 a second - and each repeat
    // was staging a discard. Three seconds of a leaning thumb was eighty files.
    // The wheel already had this lock; the keyboard did not.
    if (e.repeat) return;
    if (e.timeStamp - keyLock < DECK_KEY_LOCK_MS) return;
    keyLock = e.timeStamp;
    deckStep(grid, step);
  });
  grid.tabIndex = 0;
}

/* Put the answer back on the card. Everything needed is already in the staging
   Map and the Set, so this is a pure redraw and can run after any render. */
/* The last thing in the deck. Without it the queue simply stops on card 200
   of 7,866 with nothing to say so, which reads as the queue being finished.
   It is a real snap point, so scrolling reaches it like any other card. */
function deckEndCard(view, message) {
  const grid = document.getElementById(view === 'review' ? 'reviewGrid' : 'trainingGrid');
  if (!grid || !grid.classList.contains('is-deck')) return null;
  let end = grid.querySelector('.deck-end');
  if (!end) {
    end = document.createElement('div');
    end.className = 'review-tile deck-end';
    grid.appendChild(end);
  }
  end.innerHTML = '';
  const text = document.createElement('div');
  text.className = 'deck-end-text';
  text.textContent = message;
  end.appendChild(text);
  return end;
}

function refreshDeckEnd(view) {
  const grid = document.getElementById(view === 'review' ? 'reviewGrid' : 'trainingGrid');
  if (!grid || !grid.classList.contains('is-deck')) return;
  if (view === 'review') {
    const seen = reviewItems.length;
    const more = reviewPending > seen;
    const decided = reviewPassed.size + reviewKept.size;
    const end = deckEndCard('review', reviewHasMore
      ? `${seen} loaded so far — keep scrolling for more`
      : more
        ? `${seen} of ${reviewPending.toLocaleString('en-GB')} shown.`
          + ' Apply this pass and the next lot will load.'
        : `That is all ${seen} of them.`);
    if (end && decided) {
      const note = document.createElement('div');
      note.className = 'deck-end-text';
      note.textContent = `${reviewPassed.size} will be discarded, `
        + `${reviewKept.size} kept. Nothing has happened yet.`;
      end.appendChild(note);
      const acts = document.createElement('div');
      acts.className = 'review-acts';
      const apply = document.createElement('button');
      apply.type = 'button';
      apply.className = 'btn review-del';
      apply.textContent = `Apply — discard ${reviewPassed.size}`;
      apply.addEventListener('click', applyReviewDeck);
      const undo = document.createElement('button');
      undo.type = 'button';
      undo.className = 'btn btn-quiet';
      undo.textContent = 'Undo all';
      undo.addEventListener('click', undoReviewDeck);
      acts.append(apply, undo);
      end.appendChild(acts);
    }
    return;
  }
  // Training samples a fixed batch, so the end of the deck is where a batch is
  // sent or swapped. Both live in the header, which deck mode hides, so they
  // are offered here instead - otherwise the deck is a dead end after 24.
  const end = deckEndCard('training', trainingAnswers.size
    ? `${trainingAnswers.size} answered of ${trainingItems.length}`
    : `${trainingItems.length} in this batch — none answered yet`);
  if (!end) return;
  const acts = document.createElement('div');
  acts.className = 'review-acts';
  const send = document.createElement('button');
  send.type = 'button';
  send.className = 'btn';
  send.textContent = 'Submit answers';
  send.disabled = !trainingAnswers.size;
  send.addEventListener('click', () => {
    const real = document.getElementById('trainingSubmit');
    if (real) submitTrainingAnswers(real);
  });
  const more = document.createElement('button');
  more.type = 'button';
  more.className = 'btn btn-quiet';
  more.textContent = 'Another batch';
  more.addEventListener('click', () => {
    if (trainingAnswers.size
        && !confirm('Discard the answers you have not submitted?')) return;
    loadTraining({ force: true });
  });
  acts.append(send, more);
  end.appendChild(acts);
}

function rebuildDeckChrome(view) {
  const card = document.getElementById(BROWSE_VIEWS[view].card);
  const grid = document.getElementById(view === 'review' ? 'reviewGrid' : 'trainingGrid');
  if (!card || !grid) return;
  card.querySelectorAll('.deck-close, .deck-progress').forEach((el) => el.remove());
  const stale = grid.querySelector('.deck-end');
  if (stale) stale.remove();
  deckChrome(card, grid, view);
  deckGestures(grid);
  refreshDeckStamps();
  refreshDeckEnd(view);
  // The bar is rendered by syncReviewBar during the LOAD, which happens before
  // deck mode is switched on - so on first open it still carried the grid's
  // wording ("Pick the ones that are wrong", "Select all", "Delete selected")
  // and only corrected itself once something was pressed.
  if (view === 'review') syncReviewBar();
}

function refreshDeckStamps() {
  if (currentView === 'training') {
    document.querySelectorAll('#trainingGrid .review-tile:not(.deck-end)').forEach((tile) => {
      const verdict = trainingAnswers.get(Number(tile.dataset.id))
        || trainingAnswers.get(tile.dataset.id) || null;
      deckStamp(tile, verdict, {
        belongs: 'Fits', not_belongs: 'Does not fit', unsure: 'Unsure',
      }[verdict]);
    });
  } else if (currentView === 'review') {
    document.querySelectorAll('#reviewGrid .review-tile:not(.deck-end)').forEach((tile) => {
      const id = Number(tile.dataset.id);
      const kept = reviewKept.get(id);
      if (kept) {
        deckStamp(tile, kept,
                  { keep: 'Not a mismatch', keep_anyway: 'Keep anyway' }[kept]);
      } else if (reviewPassed.has(id)) {
        deckStamp(tile, 'discard', 'Discard');
      } else {
        deckStamp(tile, null);
      }
    });
  }
}

/* The verdict belongs WITH THE BUTTONS, not floating over the picture.

   It used to be an overlay pinned to the top-left of the image, which put it
   in the two worst possible places at once: underneath the fixed position
   counter, and - whenever the deck sat a few pixels off a card boundary -
   directly below the PREVIOUS card's buttons. The result was a lit "Keep
   anyway" with a "Discard" label seemingly attached to it, which is exactly
   what was reported. A label inside the card's own bottom block cannot be
   read as belonging to a neighbour, because the neighbour's is a screen away.

   The picture still carries the verdict as a coloured edge, which is what
   makes it glanceable while swiping; the WORDS are next to the controls they
   describe. */
function deckStamp(tile, key, text) {
  let row = tile.querySelector('.deck-verdict');
  const acts = tile.querySelector('.review-acts');
  tile.classList.remove('verdict-discard', 'verdict-keep', 'verdict-keep_anyway');
  if (!key) {
    if (row) row.remove();
    return;
  }
  if (!row) {
    row = document.createElement('div');
    row.className = 'deck-verdict';
    if (acts) tile.insertBefore(row, acts);
    else tile.appendChild(row);
  }
  row.className = `deck-verdict is-${key}`;
  row.textContent = text || '';
  tile.classList.add(`verdict-${key}`);
}

// A narrow window is as unusable for the grid as a phone is, so the layout
// decides, not the input device. Re-checked on rotation too, which fires
// resize on every mobile browser.
/* A phone's viewport changes height when the address bar shows or hides, and
   the deck is positioned at a whole multiple of the OLD height - so after the
   change it sits between two cards, showing the bottom of one and the top of
   the next. Re-snap to whichever card was current. */
window.addEventListener('resize', () => {
  if (!currentView) return;
  const grid = document.getElementById(
    currentView === 'review' ? 'reviewGrid' : 'trainingGrid');
  syncDeckMode();
  if (!grid || !grid.classList.contains('is-deck')) return;
  // The card is a NODE, so a viewport change needs no remembered index and no
  // arithmetic - just put the same node back at the top once the layout has
  // settled. Applied twice because the height reads back stale on the first
  // frame after the address bar moves, and rAF alone does not fire in a
  // hidden tab.
  deckAlign(grid);
  requestAnimationFrame(() => deckAlign(grid));
  setTimeout(() => deckAlign(grid), 120);
});


/* ---------------------------------------------------------------------------
   The training queue
   ---------------------------------------------------------------------------
   A random sample of the same population the rules scan, judged WITHOUT being
   told what the rules thought. That blindness is the whole feature: a label
   cast while looking at the machine's guess is a vote on the guess, and the
   one number this queue exists to produce - how much the rules MISS - cannot
   be recovered from votes on what they already found.

   So a tile here shows the picture and the account and nothing else. No
   reason, no score, no hint that this file was or was not flagged.

   Nothing is deleted from this screen either. The sample has to stay a random
   sample of the library; deleting from it would make the next round a sample
   of whatever survived the last one.
   ------------------------------------------------------------------------ */

let trainingItems = [];
// media_id -> verdict, staged on the page and not yet sent. A slip has to be
// visible and undoable, which means the answer cannot leave until it is
// confirmed - and the tile has to stay put wearing what you chose.
let trainingAnswers = new Map();

/* force: throw away whatever is staged and fetch a new batch. Without it this
   is a no-op while answers are waiting to be submitted - anything that reloads
   the view for its own reasons must not take un-submitted work with it. */
async function loadTraining({ force = false } = {}) {
  if (!force && trainingAnswers.size) {
    // Already answered, still unsent: leave the screen exactly as it is.
    syncTrainingBar();
    return;
  }
  const grid = document.getElementById('trainingGrid');
  grid.innerHTML = '<div class="media-loading">Loading…</div>';
  try {
    const res = await fetch('/api/media/training?limit=24');
    const data = res.ok ? await res.json() : { items: [] };
    trainingItems = data.items || [];
    trainingAnswers = new Map();
    grid.innerHTML = '';
    for (const item of trainingItems) grid.appendChild(trainingTile(item));
    document.getElementById('trainingEmpty').hidden = trainingItems.length > 0;
    if (deckActive) { rebuildDeckChrome('training'); }
    renderLabelStats(data.stats);
    syncTrainingBar();
  } catch (e) {
    grid.innerHTML = '<div class="media-empty">Could not load the sample.</div>';
  }
}

function renderLabelStats(stats) {
  const el = document.getElementById('trainingStats');
  if (!el || !stats) return;
  const pct = (v) => (v === null || v === undefined ? '—' : Math.round(v * 100) + '%');
  const judged = Object.values(stats.training || {}).reduce((a, b) => a + b, 0);
  el.textContent = `${judged} judged · precision ${pct(stats.precision)}`
    + ` (n=${stats.precision_n || 0}) · recall ${pct(stats.recall)}`
    + ` (n=${stats.recall_n || 0})`;
  const c = stats.confusion || {};
  el.title = `flagged and you agreed: ${c.flagged_and_wrong || 0}\n`
    + `flagged but fine: ${c.flagged_but_fine || 0}\n`
    + `MISSED (you said it does not belong, the rules said nothing): ${c.missed || 0}\n`
    + `correctly left alone: ${c.correctly_left_alone || 0}`;
}

function trainingTile(item) {
  const tile = document.createElement('div');
  tile.className = 'review-tile';
  tile.dataset.id = item.media_id;

  const shot = document.createElement('div');
  shot.className = 'review-shot';
  const img = document.createElement('img');
  img.loading = 'lazy';
  img.alt = '';
  img.src = thumbnailUrlFor(item);
  img.addEventListener('error', () => { shot.textContent = '🖼'; }, { once: true });
  shot.appendChild(img);
  shot.addEventListener('click', () => openMediaPreview(item, trainingItems));

  const body = document.createElement('div');
  body.className = 'review-body';
  const who = document.createElement('div');
  who.className = 'review-reason';
  who.textContent = item.profile || '(no account)';
  const ask = document.createElement('div');
  ask.className = 'review-detail';
  // Naming the account in the question rather than saying "here": "does this
  // belong here" reads as "is this the right person", which is a different
  // question with a different answer.
  ask.textContent = item.profile
    ? `Does it match the rest of ${item.profile}?`
    : 'Does this look like the rest of its folder?';
  body.append(who, ask);

  // What the rest of the account looks like. This is the reference the
  // question needs: an art account and a cosplay account both post pictures
  // of the same characters, and without seeing the account's own output there
  // is no way to answer without looking it up somewhere else.
  // Always built, even when empty: the strip is a fixed slice of the card's
  // height, so a file whose account has nothing else does not produce a
  // shorter card than its neighbours.
  const strip = document.createElement('div');
  strip.className = 'sibling-strip';
  strip.title = `Other files from ${item.profile || 'this account'}`;
  for (const sib of (item.siblings || [])) {
    const s2 = document.createElement('img');
    s2.loading = 'lazy';
    s2.alt = '';
    s2.src = thumbnailUrlFor(sib);
    s2.addEventListener('error', () => s2.remove(), { once: true });
    strip.appendChild(s2);
  }
  if (!strip.children.length) {
    const none = document.createElement('span');
    none.className = 'sibling-none';
    // Said out loud rather than left as an empty gap: with no reference this
    // file cannot really be judged, and "?" is the honest answer.
    none.textContent = 'nothing else from this account yet';
    strip.appendChild(none);
  }
  body.appendChild(strip);

  const acts = document.createElement('div');
  acts.className = 'review-acts';
  for (const [label, verdict, title] of [
    ['Fits', 'belongs',
     'Same kind of thing as the strip below - whoever is in it'],
    ['Does not fit', 'not_belongs',
     'A different kind of thing from the rest of this account: a photo among '
     + 'drawings, a drawing among photos, food, a screenshot'],
    ['?', 'unsure',
     'Cannot tell - recorded, and left out of the numbers'],
  ]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-quiet';
    b.textContent = label;
    b.title = title;
    if (verdict === 'unsure') b.style.flex = '0 0 auto';
    b.dataset.verdict = verdict;
    b.addEventListener('click', () => stageAnswer(item, verdict, tile));
    acts.appendChild(b);
  }

  tile.append(shot, body, acts);
  return tile;
}

/* Clicking an answer marks the tile. Clicking the SAME answer again clears it,
   which is how a mis-click is undone - the gesture that caused it undoes it,
   with no separate undo to find. */
function stageAnswer(item, verdict, tile) {
  if (trainingAnswers.get(item.media_id) === verdict) {
    trainingAnswers.delete(item.media_id);
  } else {
    trainingAnswers.set(item.media_id, verdict);
  }
  const chosen = trainingAnswers.get(item.media_id) || null;
  tile.classList.toggle('is-answered', chosen !== null);
  // In the deck the buttons are below the fold of the eye, not of the page:
  // the stamp is what tells you at a glance what you said last time.
  if (deckActive) {
    deckStamp(tile, chosen, {
      belongs: 'Fits', not_belongs: 'Does not fit', unsure: 'Unsure',
    }[chosen]);
  }
  tile.querySelectorAll('.review-acts button').forEach((b) => {
    const on = b.dataset.verdict === chosen;
    b.classList.toggle('is-chosen', on);
    b.setAttribute('aria-pressed', String(on));
  });
  syncTrainingBar();
  if (deckActive) refreshDeckEnd('training');
}

/* The browser's own "leave site?" prompt, which is the one people recognise,
   and the only warning that can catch a closed tab or a typed URL. Registered
   once and armed only while something is actually staged. */
window.addEventListener('beforeunload', (e) => {
  // Either queue: answers staged in training, or a review pass not yet applied.
  if (!trainingAnswers.size && !(reviewPassed.size || reviewKept.size)) return;
  e.preventDefault();
  e.returnValue = '';
});

function syncTrainingBar() {
  const bar = document.getElementById('trainingBar');
  if (!bar) return;
  const n = trainingAnswers.size;
  bar.hidden = trainingItems.length === 0;
  const left = trainingItems.length - n;
  document.getElementById('trainingStaged').textContent = n
    ? `${n} answered, ${left} still to go — nothing is saved until you submit`
    : 'Answer some, then submit them together';
  document.getElementById('trainingSubmit').disabled = n === 0;
}

function clearTrainingAnswers() {
  trainingAnswers = new Map();
  document.querySelectorAll('#trainingGrid .review-tile:not(.deck-end)').forEach((tile) => {
    tile.classList.remove('is-answered');
    tile.querySelectorAll('.review-acts button').forEach((b) => {
      b.classList.remove('is-chosen');
      b.setAttribute('aria-pressed', 'false');
    });
  });
  syncTrainingBar();
}

async function submitTrainingAnswers(btn) {
  if (!trainingAnswers.size) return;
  const decisions = [...trainingAnswers].map(([media_id, verdict]) =>
    ({ media_id, verdict }));
  const left = trainingItems.length - decisions.length;
  if (left && !confirm(`Send ${decisions.length} answer(s)?`
      + ` ${left} file(s) in this batch are unanswered and will come back later.`)) return;
  btn.disabled = true;
  const was = btn.textContent;
  btn.textContent = 'Sending…';
  try {
    const res = await fetch('/api/media/training/decide', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ decisions }),
    });
    if (!res.ok) throw new Error(res.status);
    const data = await res.json();
    renderLabelStats(data.stats);
    // Answered files are gone from the sample for good; whatever was left
    // unanswered comes back in a later batch, so a fresh one is fetched.
    trainingAnswers = new Map();
    await loadTraining({ force: true });
  } catch (e) {
    alert('Those did not go through — nothing was saved.');
  } finally {
    btn.disabled = false;
    btn.textContent = was;
  }
}


/* ---------------------------------------------------------------------------
   Checking your own answers
   ---------------------------------------------------------------------------
   The consistency checks found 9 suspects in 610 answers, which is a result
   rather than a shortfall - there were no same-post contradictions and no
   near-identical pictures answered both ways. So this view is not only a
   suspicion list: it shows the answers back, with the same account strip they
   were given against, and puts anything flagged at the top.

   "Does not fit" is the default filter because those are the answers that
   would drive a deletion; a slip there costs a file, a slip the other way
   costs only a statistic.
   ------------------------------------------------------------------------ */

let checkItems = [];

const VERDICT_LABEL = {
  belongs: 'Fits', not_belongs: 'Does not fit', unsure: 'Not sure',
};

async function loadCheck() {
  const grid = document.getElementById('checkGrid');
  grid.innerHTML = '<div class="media-loading">Loading…</div>';
  const verdict = document.getElementById('checkVerdict').value;
  // The empty state says which list is empty, not a generic nothing.
  document.getElementById('checkEmpty').textContent = verdict === 'disagree'
    ? 'You and the tagger agreed on everything you have answered.'
    : 'Nothing answered that way yet.';
  try {
    const res = await fetch(`/api/media/labels/mine?verdict=${encodeURIComponent(verdict)}&limit=120`);
    const data = res.ok ? await res.json() : { items: [], counts: {} };
    checkItems = data.items || [];
    grid.innerHTML = '';
    for (const item of checkItems) grid.appendChild(checkTile(item));
    document.getElementById('checkEmpty').hidden = checkItems.length > 0;
    const c = data.counts || {};
    // In the disagreement view the interesting numbers are the two directions
    // of disagreement, not the tally of answers.
    document.getElementById('checkCount').textContent = verdict === 'disagree'
      ? `${data.missed || 0} the tagger missed · `
        + `${data.kept_over_rule || 0} it flagged that you kept`
      : `${(c.not_belongs || 0)} does not fit · ${(c.belongs || 0)} fits · `
        + `${(c.unsure || 0)} not sure · ${data.suspect_total || 0} flagged as inconsistent`;
  } catch (e) {
    grid.innerHTML = '<div class="media-empty">Could not load your answers.</div>';
  }
}

function checkTile(item) {
  const tile = document.createElement('div');
  tile.className = 'review-tile';
  // Two different signals, and they must not share a colour. The amber outline
  // means "the consistency checks queried this ANSWER"; in the disagreement
  // view that is irrelevant, and showing it there just marked five tiles for a
  // reason that had nothing to do with why the list was on screen.
  if (item.disagreement) {
    tile.classList.add(item.rule_said ? 'is-rule-wrong' : 'is-rule-blind');
  } else if (item.suspect) {
    tile.classList.add('is-suspect');
  }
  tile.dataset.id = item.label_id;

  const shot = document.createElement('div');
  shot.className = 'review-shot';
  const img = document.createElement('img');
  img.loading = 'lazy';
  img.alt = '';
  img.src = thumbnailUrlFor(item);
  img.addEventListener('error', () => { shot.textContent = '🖼'; }, { once: true });
  shot.appendChild(img);
  shot.addEventListener('click', () => openMediaPreview(item, checkItems));

  const body = document.createElement('div');
  body.className = 'review-body';
  const said = document.createElement('div');
  said.className = 'review-reason';
  // In the disagreement view the heading is the direction, because that is
  // what the tile is FOR; what you answered is already implied by it.
  said.textContent = item.disagreement
    ? (item.rule_said ? 'The tagger flagged this — you kept it'
                      : 'The tagger missed this')
    : `You said: ${VERDICT_LABEL[item.verdict] || item.verdict}`;
  const why = document.createElement('div');
  why.className = 'review-detail';
  // In order: what the tagger thought (the point of the disagreement view),
  // then any inconsistency, then just the account.
  why.textContent = item.rule_said
    ? `it said: ${item.rule_said}`
    : (item.disagreement ? (item.profile || '') : (item.suspect || item.profile || ''));
  why.title = item.disagreement || item.suspect || item.path;
  if (item.suspect && !item.disagreement) why.classList.add('is-suspect-note');
  if (item.disagreement) why.classList.add('is-disagree-note');
  body.append(said, why);

  const strip = document.createElement('div');
  strip.className = 'sibling-strip';
  strip.title = `Other files from ${item.profile || 'this account'}`;
  for (const sib of (item.siblings || [])) {
    const s2 = document.createElement('img');
    s2.loading = 'lazy';
    s2.alt = '';
    s2.src = thumbnailUrlFor(sib);
    s2.addEventListener('error', () => s2.remove(), { once: true });
    strip.appendChild(s2);
  }
  if (!strip.children.length) {
    const none = document.createElement('span');
    none.className = 'sibling-none';
    none.textContent = 'nothing else from this account';
    strip.appendChild(none);
  }
  body.appendChild(strip);

  const acts = document.createElement('div');
  acts.className = 'review-acts';
  for (const [label, verdict] of [['Fits', 'belongs'],
                                  ['Does not fit', 'not_belongs'],
                                  ['?', 'unsure']]) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn btn-quiet';
    b.textContent = label;
    if (verdict === item.verdict) {
      b.classList.add('is-chosen');
      b.title = 'This is what you answered';
    }
    b.addEventListener('click', () => changeLabel(item, verdict, tile));
    acts.appendChild(b);
  }

  tile.append(shot, body, acts);
  return tile;
}

async function changeLabel(item, verdict, tile) {
  if (verdict === item.verdict) return;      // already what it says
  const res = await fetch(`/api/media/labels/${item.label_id}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ verdict }),
  });
  if (!res.ok) { alert('Could not change that answer.'); return; }
  item.verdict = verdict;
  // Rewritten in place rather than reloaded: the list is being read top to
  // bottom and a reload would move everything under the pointer.
  tile.querySelector('.review-reason').textContent =
    `You said: ${VERDICT_LABEL[verdict] || verdict}`;
  tile.querySelectorAll('.review-acts button').forEach((b) => {
    b.classList.toggle('is-chosen', b.textContent ===
      ({ belongs: 'Fits', not_belongs: 'Does not fit', unsure: '?' }[verdict]));
  });
  tile.classList.add('is-changed');
}


/* ---------------------------------------------------------------------------
   The three views, for media.js and next-shell.js
   ------------------------------------------------------------------------ */

// Deck mode is applied AFTER the grid exists, because it decorates the
// tiles; and on the way OUT as well, so the fixed full-screen card can never
// be left covering the folder listing.
const andDeck = (p) => Promise.resolve(p).then(syncDeckMode, (err) => {
  syncDeckMode();
  throw err;
});

registerPageView('review', {
  card: 'reviewCard', admin: true, open: () => andDeck(loadReview()), closed: () => syncDeckMode(), init: initReviewViews,
});
registerPageView('training', { card: 'trainingCard', admin: true, open: () => andDeck(loadTraining()) });
registerPageView('check', { card: 'checkCard', admin: true, open: () => loadCheck() });

function initReviewViews() {
  const on = (id, fn, event = 'click') => {
    const el = document.getElementById(id);
    if (el) el.addEventListener(event, fn);
  };
  on('reviewBtn', () => setBrowseView('review'));
  on('trainingBtn', () => setBrowseView('training'));
  on('checkBtn', () => setBrowseView('check'));
  on('checkClose', closeBrowseView);
  on('checkVerdict', loadCheck, 'change');
  on('trainingClose', closeBrowseView);
  on('trainingMoreBtn', () => {
    if (trainingAnswers.size
        && !confirm('Discard the answers you have not submitted?')) return;
    loadTraining({ force: true });
  });
  on('trainingClear', clearTrainingAnswers);
  const submitBtn = document.getElementById('trainingSubmit');
  if (submitBtn) submitBtn.addEventListener('click', () => submitTrainingAnswers(submitBtn));
  on('reviewClose', closeBrowseView);
  on('reviewProfilesBtn', toggleProfiles);
  // The grid acts on a selection; the deck acts on the pass. Same two buttons,
  // routed here rather than rebound when the mode changes - rebinding a
  // listener on a mode flip is how this project once got a control that fired
  // twice.
  on('reviewSelectAll', () => (deckActive ? undoReviewDeck() : toggleSelectAllReview()));
  on('reviewKeep', () => applyReviewSelection('keep'));
  on('reviewKeepAnyway', () => applyReviewSelection('keep_anyway'));
  on('reviewDelete', () => (deckActive ? applyReviewDeck() : applyReviewSelection('delete')));

  const scanBtn = document.getElementById('reviewScanBtn');
  if (scanBtn) scanBtn.addEventListener('click', () => rescanReview(scanBtn));
  const reasonSel = document.getElementById('reviewReason');
  if (reasonSel) reasonSel.addEventListener('change', () => pickReviewReason(reasonSel));

  // The badge is why the queue gets looked at at all, so it is filled before
  // anyone opens the card.
  refreshReviewCount();
}
