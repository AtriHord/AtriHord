// Which scenes suit which music. The music page tells the visualizer the song's style (its strongest Discogs style
// from the AI genre index, e.g. "Electro House", "Dubstep", "Soundtrack"); this file sorts it into one of 16 genre
// groups (for the label, the pace and the MilkDrop presets picked for it by watching them with music), and gives it a
// place in the genre space (below). In "By genre" the conductor plays the scenes nearest to the song's style, and
// the set changes when a song of another style starts.
//   VisGenres.family('Tech Trance') -> 'trance'      (null: no style or an unknown one -> every scene)
//   VisGenres.near('Tech Trance', names, 20) -> the 20 of the names nearest to that style (unplaced ones always)
//   VisGenres.pool('trance', names)  -> the names listed for the group (a scene in no group suits every group)
//   VisGenres.spread(list)           -> the list with look-alike scenes kept apart
//   VisGenres.FAMILIES[f]            -> { label, slow, scenes }   slow: changes come after twice as many phrases
(function () {
  'use strict';
  const FAMILIES = {
    house: { label: "House", slow: false,   // house, deep / tropical / progressive house, nu-disco, garage
      scenes: [
        "_Mig_085",
        "Geiss - Desert Rose 4",
        "martin - move this body",
        "martin - another kind of groove",
        "GreatWho - Lasershow"] },
    electro: { label: "Electro", slow: false,   // electro house, electro, big room, bassline, big beat
      scenes: [
        "$$$ Royal - Mashup (197)",
        "444",
        "fishbrain + flexi - stitchcraft",
        "suksma - water cooled red uranium vs dotes - freeenergynow.net",
        "ORB - Fire and Fumes 2"] },
    dubstep: { label: "Dubstep", slow: false,   // dubstep, halftime, riddim, future bass
      scenes: [
        "$$$ Royal - Mashup (220)",
        "$$$ Royal - Mashup (253)",
        "shifter - dark tides bdrv mix",
        "Flexi - alien fish pond"] },
    dnb: { label: "Drum & Bass", slow: false,   // drum and bass, jungle, breaks
      scenes: [
        "Rovastar - Trippy Sperm (Jelly)",
        "flexi - hyperspaceflight (bn cn Jelly 4)",
        "martin - tunnel race",
        "Adam Eatit Mashup FX 2 martin - disco mix + Lodus + Geiss + Ludicrous speed + Baked Ft another AdamFX Mashup 7_1",
        "Flexi + Martin - astral projection",
        "Flexi - reality tunnel"] },
    hiphop: { label: "Hip hop", slow: false,   // trap, cloud rap, grime, phonk, hip hop
      scenes: [
        "Flexi + fiShbRaiN - operation fatcap II",
        "LuxXx - Subtle HipHopFlake",
        "Milk Artist At our Best - FED - SlowFast Ft AdamFX n Martin - HD CosmoFX",
        "PieturP - triptrap_(ultimate-trip-mix)",
        "Flexi, fishbrain, Geiss + Martin - tokamak witchery"] },
    pop: { label: "Pop", slow: false,   // k-pop, j-pop, dance-pop, synth-pop, reggaeton, ballads
      scenes: [
        "_Mig_COLORFUL9",
        "martin - baby one more time",
        "martin - bombyx mori",
        "suksma - Rovastar - Sunflower Passion (Enlightment Mix)_Phat_edit + flexi und martin shaders - circumflex in character classes in regular expression",
        "Eo.S. + Zylot - skylight (Stained Glass Majesty mix)",
        "ORB - Depth Charge 2",
        "An AdamFX n Martin Infusion 2 flexi - Why The Sky Looks Diffrent Today - AdamFx n Martin Infusion - Tack Tile Disfunction B",
        "_Mig_014_version2",
        "Martin - cool morning",
        "Adam Eatit Mashup FX 2 martin - disco mix + Lodus + Geiss + Ludicrous speed + Aderrasi 2_1"] },
    trance: { label: "Trance", slow: false,   // trance, tech / progressive trance, hands up
      scenes: [
        "A Tribute to Martin - bombyx mori - Ft Flexi - AdamFX - StahlRegen - Krash - Rovastar -  Hd in Milk T",
        "_Mig_028",
        "158",
        "shifter - feathers (angel wings)_phat_remix relief 2",
        "Rovastar + Loadus + Geiss - FractalDrop (Triple Mix)",
        "Martin - journey into space",
        "martin, flexi, fishbrain + sto - enterstate [random mashup]",
        "Flexi + Martin - tunnel of supraschismatika",
        "martin - skywards"] },
    psy: { label: "Psytrance", slow: false,   // psytrance, goa
      scenes: [
        "Cope - Passage (mandala mix)",
        "_Mig_004_version2",
        "Rovastar-altarsofmadness(forgottenrea",
        "Martin N AdamFX Infusion = Phat+Yin+Eo.S_Mandala Chaser Ft AdamFX n Martin - The Beast Mandala Chaser FX H",
        "EVET - RGB Singularity",
        "Aderrasi - Curse of the Mirror Emu",
        "$$$ Royal - Mashup (160)",
        "sawtooth grin roam",
        "orb - toxic goo"] },
    techno: { label: "Techno", slow: false,   // techno, minimal, acid
      scenes: [
        "Eo.S. + Phat - cubetrace - v2",
        "Geiss - Myriad Mosaics",
        "Martin - acid wiring",
        "Ishan - Anuera",
        "Martin - charisma",
        "ORB - Waaa",
        "ORB - Sandblade",
        "Zylot - True Visionary (Final Mix)",
        "Stahlregen & Boz + Eo.S + Geiss + Phat + Rovastar + Zylot - Machine Code [Jelly]"] },
    hard: { label: "Hard dance", slow: false,   // hardstyle, hardcore, happy hardcore, hard house, gabber
      scenes: [
        "11",
        "Geiss - 3 layers (Tunnel Mix)",
        "Flexi - blame hexcollie twice",
        "martin - bring up the big guns",
        "martin - sparky caleidoscope",
        "yin - 253 - Artificial poles of the continuum (remix #3)",
        "martin + stahlregen - martin in da mash 12",
        "Aderrasi - Storm of the Eye (Thunder) - mash0000 - quasi pseudo meta concentrics"] },
    ambient: { label: "Ambient", slow: true,   // ambient, chillwave, downtempo, lo-fi, trip hop
      scenes: [
        "cope - the drain to heaven",
        "$$$ Royal - Mashup (431)",
        "ORB - Blue Emotion",
        "Geiss - Tokamak Plus 2",
        "martin - castle in the air",
        "martin - infinity (2010 update)",
        "martin - stormy sea (2010 update)",
        "martin + stahlregen - martin in da mash 14",
        "cope - soar (v2.0)"] },
    cinematic: { label: "Cinematic", slow: true,   // soundtrack, score, classical, choral
      scenes: [
        "_Rovastar + Geiss - Hurricane Nightmare (Posterize Mix)",
        "_Vovan + Geiss - Bass With Flover (Feedback Mix) 2",
        "martin - angel flight",
        "martin - crystal alley",
        "martin - dark galaxy",
        "martin - The Bridge of Khazad-Dum",
        "Flexi + Rovastar - Fractopia [lovecraft]",
        "suksma - nip tuck",
        "flexi - borderline imagery",
        "martin + stahlregen - martin in da mash 12a",
        "ech0 - liquid firesticks I"] },
    folk: { label: "Folk", slow: true,   // folk, medieval, nordic, neofolk, dungeon synth
      scenes: [
        "_Geiss - untitled",
        "martin - sunset over the river",
        "TonyMilkdrop - Magellan's Nebula [Flexi - fancy + $this shall not retain]",
        "stahlregen & geiss + rovastar - fields of flowers (mashup 9 - space flower rmx) - mash0001 - pack em in, we got a long haul + flashlight",
        "Eo.S. + Geiss - glowsticks v2 02 (Relief Mix)",
        "flexi - inter state"] },
    synthwave: { label: "Synthwave", slow: false,   // synthwave, vaporwave, chiptune, outrun
      scenes: [
        "Fumbling_Foo & Flexi, Martin, Orb, Unchained - Star Nova v7b",
        "Krash - War Machine (Shifting Complexity Mix)",
        "martin - reflections on black tiles",
        "martin [shadow harlequins shape code] - fata morgana",
        "Phat + Zylot + Eo.S. - work with lines",
        "Rovastar - Torrid Tales",
        "yin - 190 - Temporal fluctuations",
        "yin - 191 - Temporal singularities",
        "Unchained - Rewop",
        "Unchained - Fuzzy Sciences",
        "Eo.S. + Phat - Emergent factors",
        "martin - disco mix 4"] },
    rock: { label: "Rock & Metal", slow: false,   // rock, metal, punk
      scenes: [
        "Stahlregen + martin + others - Psychedelic Metal Flower",
        "Cope - The Neverending Explosion of Red Liquid Fire",
        "Flexi, martin + geiss - painterly rogue wave strike",
        "martin - attack of the beast",
        "Zylot - Star Ornament",
        "ORB - Magma Pool",
        "TonyMilkdrop - Magellan's Nebula [Flexi - you enter first + multiverse]"] },
    industrial: { label: "Industrial", slow: false,   // industrial, experimental, glitch, breakcore, noise
      scenes: [
        "_Mig_079",
        "$$$ Royal - Mashup (273)",
        "flexi - what is the matrix",
        "Flexi - alien fader",
        "Aderrasi - Veil of Steel (Steel Storm) - mash0000 - bob ross finally loses it",
        "_Geiss - Artifact 01",
        "Rovastar - Explosive Minds",
        "Unchained & Rovastar - Wormhole Pillars (Hall of Shadows mix)",
        "$$$ Royal - Mashup (441)",
        "stahlregen + geiss + shifter - babylon",
        "Flexi - the distant point between derivative"] },
  };

  // Style names (lower case) that the patterns would place wrongly; then the patterns, IN ORDER (the first match
  // wins: "Electro House" is electro, not house; "Dance-pop" is pop; "Dark Ambient" is industrial).
  const STYLES = {
    instrumental: 'hiphop', 'dj battle tool': 'hiphop', 'hands up': 'trance', 'hard trance': 'hard',
    'dark ambient': 'industrial', 'symphonic rock': 'rock', 'disco polo': 'pop', bassline: 'electro',
  };
  const PATTERNS = [
    [/psy|goa/, 'psy'],
    [/hardstyle|hardcore|gabber|hard ?dance|hard house|jumpstyle|speedcore|frenchcore/, 'hard'],
    [/trance|eurodance/, 'trance'],
    [/techno|minimal|acid|tech house/, 'techno'],
    [/drum n bass|drum and bass|jungle|breakbeat|breaks|neurofunk|liquid funk/, 'dnb'],
    [/dubstep|halftime|riddim|brostep|future bass|glitch hop|bass music/, 'dubstep'],
    [/synthwave|vaporwave|chiptune|outrun|retrowave|italo|future funk/, 'synthwave'],
    [/industrial|experimental|glitch|breakcore|noise|ebm|darkwave|idm|witch house/, 'industrial'],
    [/hip ?hop|rap|trap|grime|drill|phonk|gangsta|horrorcore|boom bap|turntablism/, 'hiphop'],
    [/rock|metal|punk|grunge|emo|shoegaze/, 'rock'],
    [/soundtrack|score|classical|baroque|romantic|opera|choral|orchestral|contemporary|musical|video game/, 'cinematic'],
    [/folk|medieval|nordic|celtic|dungeon synth|country|bluegrass|world|acoustic|renaissance|pagan|tribal/, 'folk'],
    [/ambient|chill|downtempo|lounge|lo-?fi|trip hop|new age|easy listening|jazz|bossa|piano/, 'ambient'],
    [/electro|big room|big beat|fidget|complextro|moombah/, 'electro'],
    [/pop|ballad|reggaeton|latin|dancehall|schlager|funk|soul|r&b|eurobeat/, 'pop'],
    [/house|disco|garage|dance|edm/, 'house'],
  ];

  function family(style) {
    if (!style) return null;
    const s = String(style).split('---').pop().trim().toLowerCase();
    if (STYLES[s]) return STYLES[s];
    for (const [re, f] of PATTERNS) if (re.test(s)) return f;
    return null;
  }

  // ---- the genre space ----------------------------------------------------------------------------------------
  // Every style has a place: the centre of its songs in the genre model's embedding space (the first 8 principal
  // axes of the track embeddings of one large library; a unit is the spread of the first axis). What sounds alike
  // lies close: dubstep is 0.4 from drum n bass, 2.8 from soundtrack. A scene is placed at the genre groups it
  // suits, the best fit first; its distance to a song is that to its nearest place, the second and third place
  // counting as PENALTY farther. "By genre" plays the scenes nearest to the song's style - so a style between
  // two groups gets scenes of both, and the pool is the same size for every style.
  const AT = {
    'cloud rap': [0.12, -0.68, 0.68, -0.38, -0.48, -0.23, -0.03, 0.25],
    bassline: [0.71, -0.3, -0.49, -0.23, -0.37, 0.4, -0.02, 0.02],
    medieval: [-2.17, 0.44, 0.11, -0.2, 0.02, -0.02, 0.03, -0.23],
    'symphonic rock': [-2.08, 0.29, -0.05, 0.28, -0.16, 0, 0.19, -0.05],
    soundtrack: [-2.17, 0.17, -0.16, 0.08, -0.11, 0.15, -0.01, -0.16],
    score: [-2.26, 0.18, -0.19, 0.08, -0.13, 0.21, -0.03, -0.16],
    ambient: [-1.64, 0.12, -0.01, -0.23, 0.13, 0.05, -0.26, 0.02],
    ballad: [-1.23, 0.67, 0.59, 0.36, -0.12, -0.36, 0.03, 0.17],
    breakcore: [0.14, -1.17, -0.22, 0.05, 0.12, -0.22, 0.45, -0.24],
    experimental: [-0.39, -0.73, -0.06, -0.33, 0.03, -0.04, -0.09, 0.16],
    'heavy metal': [-1.28, -0.31, -0.1, 0.51, -0.28, -0.26, 1.14, 0.58],
    industrial: [-0.8, -0.66, -0.31, 0.26, 0.31, 0.05, 0.39, 0.51],
    synthwave: [0.07, -0.41, -0.2, -0.3, 0.64, -0.02, 0.1, 0.27],
    contemporary: [-2.07, 0.26, -0.2, 0.02, -0.23, 0.04, -0.03, -0.31],
    'modern classical': [-2.19, 0.29, -0.04, -0.15, -0.04, 0.08, 0.16, -0.31],
    'new age': [-1.76, 0.47, 0.19, -0.49, -0.22, -0.31, -0.1, -0.59],
    trance: [0.3, 0.17, -0.65, 0.47, 0.08, -0.75, -0.25, 0.12],
    chillwave: [0.38, -0.41, 0.55, -0.26, 0.2, 0.02, -0.33, -0.05],
    'tech trance': [0.34, -0.15, -0.87, 0.39, 0.11, -0.54, -0.38, 0.07],
    dubstep: [0.38, -0.73, 0.16, 0.41, 0.19, 0.16, -0.15, -0.2],
    'electro house': [0.64, 0.12, -0.5, 0.25, -0.07, 0.22, -0.07, -0.01],
    electro: [0.43, -0.67, -0.14, -0.17, 0.41, 0.11, 0.35, 0.03],
    'progressive house': [0.45, 0.61, -0.64, -0.31, 0.1, -0.19, -0.37, 0.27],
    house: [0.7, 0.64, -0.09, -0.06, -0.15, 0.01, 0.06, 0.05],
    reggaeton: [0.45, -0.07, 0.68, -0.19, -0.08, -0.16, 0.32, -0.18],
    hardstyle: [-0.07, -0.34, -0.1, 0.58, 0.16, -0.2, -0.24, -0.13],
    'tropical house': [0.55, 0.85, 0.42, -0.17, 0.27, 0.13, 0.09, -0.03],
    'k-pop': [0.22, -0.11, 1.04, 0.38, -0.19, -0.15, 0.05, 0.14],
    halftime: [0.31, -1.07, 0.46, -0.27, -0.39, -0.05, -0.14, -0.25],
    trap: [0.27, -0.79, 0.63, -0.13, -0.45, -0.22, -0.05, 0.07],
    'drum n bass': [0.22, -0.78, 0.19, 0.29, 0.24, -0.14, 0.01, -0.26],
    'dance-pop': [0.35, 0.17, 0.88, 0.17, 0.19, -0.03, 0.04, 0.01],
    'synth-pop': [-0.32, -0.06, 0.51, 0.05, 0.25, 0, 0.03, 0.41],
    techno: [0.38, -0.5, -0.74, -0.42, -0.02, -0.25, -0.04, 0.2],
    downtempo: [0.26, -0.31, 0.34, -0.48, 0.48, -0.14, -0.09, 0.02],
    'hands up': [0.43, 0.37, -0.26, 0.72, 0.07, -0.69, -0.11, -0.14],
    'deep house': [0.47, 0.38, -0.05, -0.7, 0.43, 0.05, -0.01, 0.09],
    glitch: [0.41, -0.85, 0.09, -0.01, 0.55, 0.07, 0.16, -0.2],
    grime: [0.27, -0.8, 0.5, 0.05, -0.38, -0.32, -0.03, 0.04],
    metalcore: [-0.91, -0.45, 0.04, 0.81, -0.04, 0.09, 1.06, 0.68],
    'indie pop': [-0.02, -0.05, 1.06, 0.02, 0.08, -0.08, -0.44, 0.38],
    'psy-trance': [0.31, -0.16, -0.7, 0.27, 0.24, -0.81, -0.37, -0.22],
    'alternative rock': [-0.81, -0.35, 0.34, 0.47, -0.1, -0.07, 0.57, 0.68],
    'j-pop': [-0.38, 0.07, 0.26, 0.69, -0.06, -0.46, 0.27, 0.17],
    'deep techno': [0.29, 0.49, -0.59, -0.87, 0.16, -0.1, -0.56, 0.19],
    'hip hop': [0.43, -1.14, 0.29, -0.52, -0.28, -0.14, 0.01, -0.16],
   
    vaporwave: [0.26, -0.71, 0, -0.64, 0.01, -0.3, -0.09, 0.11],
    'neo-classical': [-1.68, 0.14, 0.07, -0.3, -0.28, -0.09, -0.03, -0.24],
    'hard house': [0.39, -0.08, -0.32, 0.34, -0.14, -1.08, -0.18, -0.36],
    ebm: [-0.09, -0.48, -0.63, -0.04, 0.38, -0.24, 0.63, 0.44],
    'big beat': [-0.05, -0.85, -0.26, 0.19, 0.09, -0.13, 0.59, 0.1],
    instrumental: [0.12, -0.96, 0.27, -0.66, -0.62, -0.44, -0.01, 0.07],
    folk: [-1.78, 0.38, 0.12, -0.39, -0.21, -0.23, 0.25, -0.29],
    horrorcore: [-0.48, -0.87, 0.29, 0.09, -0.25, -0.33, 0.27, 0.23],
    'happy hardcore': [0.2, -0.53, 0.07, 0.67, 0.38, -0.42, 0.03, -0.38],
    'dub techno': [0.22, -0.23, -0.75, -1.2, -0.06, -0.26, -0.16, 0.16],
    'progressive trance': [0.48, 0.29, -0.96, 0, 0.13, -0.71, -0.27, 0.11],
    hardcore: [0.08, -0.9, -0.1, 0.44, 0.25, -0.15, 0.22, -0.16],
    'rhythmic noise': [-0.11, -0.77, -0.76, -0.06, -0.1, 0.24, 0.01, 0.45],
   
    'disco polo': [0.43, 0.26, -0.17, 0.41, -0.12, -0.73, 0.12, -0.16],
    chiptune: [-0.22, -0.66, -0.12, 0.26, 0.15, -0.06, 0.18, 0.1],
    'gothic metal': [-1.44, 0.06, 0.12, 0.46, -0.09, 0.06, 0.55, 0.56],
   
    'uk garage': [0.66, 0.04, 0.05, -0.03, -0.63, -0.66, -0.21, -0.13],
    punk: [-0.82, -0.57, 0.01, 0.28, -0.56, -0.54, 1.03, 0.52],
    neofolk: [-1.91, -0.07, -0.06, -0.16, -0.18, -0.06, 0.34, -0.04],
    'goa trance': [-0.25, -0.37, -0.72, 0.43, 0.36, -0.63, -0.28, -0.27],
    'dungeon synth': [-1.8, 0.26, -0.04, -0.48, -0.16, -0.03, -0.21, -0.3],
    nordic: [-1.91, 0.17, 0.06, -0.33, 0.01, -0.09, 0.13, -0.02],
    gangsta: [0.2, -0.71, 0.56, -0.2, -0.71, -0.59, 0.17, -0.04],
    'nu-disco': [0.56, -0.16, -0.2, -0.84, 0.64, -0.07, 0.24, -0.13],
    'hard rock': [-1.02, -0.09, -0.12, 0.64, -0.34, -0.12, 1.24, 0.65],
    breaks: [0.36, -0.47, -0.63, 0.28, -0.07, -0.17, 0.18, 0.07],
    'euro house': [0.27, 0.37, -0.35, 0.12, -0.22, -0.92, 0.5, 0.01],
   
    'nu metal': [-0.96, -0.65, 0.05, 0.5, -0.45, -0.37, 1.29, 0.55],
    'hardcore hip-hop': [-0.07, -1.02, 0.2, -0.4, -0.56, -0.31, 0.32, 0.34],
    'progressive breaks': [0.24, 0.1, -0.51, -0.32, 0.51, 0.02, -0.37, 0.19],
    'italo-disco': [0.36, -0.06, -0.21, -0.49, 0.09, -0.38, 0.58, -0.04],
    choral: [-1.9, 0.46, 0.05, -0.2, -0.01, 0.06, 0.02, -0.03],
   
    'dj battle tool': [-0.21, -0.79, 0.2, 0.44, 0.34, -0.24, 0.53, 0.06],
   
    'doom metal': [-1.71, -0.25, -0.2, 0.13, -0.13, -0.12, 0.69, 0.52],
  };
  const FAM_AT = {
    house: [0.63, 0.68, 0.06, -0.14, 0.01, 0.03, 0.06, 0.03],
    electro: [0.62, -0.16, -0.43, 0.03, -0.08, 0.25, 0.02, 0.01],
    dubstep: [0.37, -0.78, 0.21, 0.3, 0.09, 0.12, -0.15, -0.21],
    dnb: [0.23, -0.74, 0.14, 0.28, 0.23, -0.14, 0.01, -0.24],
    hiphop: [0.19, -0.76, 0.61, -0.2, -0.44, -0.24, -0.02, 0.12],
    pop: [0.19, 0.03, 0.79, 0.23, -0.01, -0.15, 0.08, 0.08],
    trance: [0.35, 0.11, -0.63, 0.5, 0.09, -0.66, -0.26, 0.03],
    psy: [0.29, -0.17, -0.7, 0.28, 0.24, -0.8, -0.37, -0.22],
    techno: [0.37, -0.45, -0.74, -0.45, -0.01, -0.25, -0.06, 0.19],
    hard: [0.05, -0.47, -0.1, 0.51, 0.14, -0.33, -0.08, -0.17],
    ambient: [-0.97, -0.05, 0.15, -0.28, 0.19, 0.01, -0.24, 0.01],
    cinematic: [-2.18, 0.19, -0.15, 0.06, -0.12, 0.15, -0.01, -0.17],
    folk: [-1.93, 0.31, 0.07, -0.31, -0.09, -0.11, 0.11, -0.21],
    synthwave: [0.13, -0.53, -0.12, -0.38, 0.34, -0.16, 0.05, 0.18],
    rock: [-1.32, -0.18, 0.05, 0.42, -0.19, -0.1, 0.71, 0.45],
    industrial: [-0.45, -0.72, -0.2, 0.01, 0.23, 0.01, 0.2, 0.28],
  };
  // our scenes: the groups they suit, best first (a scene missing here suits everything)
  const PLACE = {
    'Ring Tunnel':       'techno trance dnb',
    'Star Gate':         'trance psy hard',
    'Mandala Bloom':     'psy house folk',
    'Pulse Field':       'electro house techno',
    'Aurora Veil':       'ambient cinematic trance',
    'Lissajous Loom':    'ambient techno psy',
    'Neon Horizon':      'synthwave electro dnb',
    'Silk Currents':     'ambient house pop',
    'Shockwave Reactor': 'hard dubstep rock',
    'Prism Lattice':     'electro psy techno',
    'Glass Tide':        'ambient cinematic house',
    'Ember Drift':       'rock folk cinematic',
    'Helix Engine':      'techno dnb psy',
    'Block Tide':        'dubstep hiphop industrial',
    'Ink Bloom':         'ambient dubstep psy',
    'Arc Storm':         'industrial hard rock',
    'Orbit Garden':      'cinematic ambient synthwave',
    'Mosaic Glass':      'pop folk ambient',
    'Mercury Pool':      'dubstep psy techno',
    'Wire Globe':        'synthwave electro techno',
    'Clockwork Rings':   'techno industrial electro',
    'Echo Ridges':       'synthwave folk cinematic',
    'Hex Hive':          'house electro dubstep',
    'Laser Fan':         'trance hard house',
    'Shard Crown':       'rock hard industrial',
    'Harp Strings':      'folk cinematic pop',
    'Bounce Line':       'hiphop house pop',
    'Pendulum Wave':     'ambient techno cinematic',
    'Pinwheel Field':    'pop folk hiphop',
    'Dance Floor':       'house hiphop electro',
    'Rail Rush':         'dnb synthwave industrial',
    'Nebula Drift':      'ambient cinematic psy',
    'Comet Run':         'trance dnb cinematic',
    'Pulsar Beam':       'trance hard dnb',
    'Event Horizon':     'cinematic dubstep ambient',
    'Star Chart':        'ambient folk synthwave',
    'Meteor Shower':     'dnb rock trance',
    'Ringed Giant':      'cinematic ambient synthwave',
    'Rain Glass':        'hiphop ambient pop',
    'Snow Flurry':       'folk ambient pop',
    'Cloud Deck':        'cinematic ambient trance',
    'Moon Swell':        'ambient cinematic folk',
    'Maelstrom':         'dubstep psy hard',
    'Fog Lanterns':      'ambient folk cinematic',
    'Cascade':           'dnb cinematic rock',
    'Frost Fern':        'folk pop ambient',
    'Night Skyline':     'hiphop synthwave house',
    'Arch Corridor':     'techno trance cinematic',
    'Rose Window':       'folk cinematic psy',
    'Tower Lights':      'hiphop electro dnb',
    'Lamp Avenue':       'synthwave dnb hiphop',
    'Stairwell':         'techno psy industrial',
    'Coffered Dome':     'house psy cinematic',
    'Spiral Lathe':      'psy trance house',
    'Poly Cage':         'electro techno synthwave',
    'Polygon Whirl':     'psy hard trance',
    'Fold Tree':         'folk ambient psy',
    'Tumbling Blocks':   'hiphop electro pop',
    'Chevron Drift':     'house electro hard',
    'Speaker Wall':      'dubstep hiphop hard',
    'Piston Row':        'industrial techno rock',
    'Tape Reels':        'hiphop synthwave house',
    'Turntable':         'hiphop house dnb',
    'Needle Meters':     'rock industrial synthwave',
    'Piano Roll':        'pop electro synthwave',
    'Turbine':           'industrial hard dnb',
    'Petal Bloom':       'pop folk house',
    'Tree Rings':        'folk ambient techno',
    'Firefly Meadow':    'folk ambient cinematic',
    'Kelp Sway':         'ambient dubstep folk',
    'Shell Spiral':      'ambient psy folk',
    'Caustic Pool':      'ambient house pop',
    'Crystal Split':     'trance rock electro',
    'Flare Chain':       'cinematic trance pop',
    'Bokeh Field':       'pop house hiphop',
    'Slat Light':        'cinematic hiphop industrial',
    'Neon Sign':         'synthwave rock electro',
    'Soap Film':         'psy ambient dubstep',
    'Paper Folds':       'pop electro folk',
    'Patchwork':         'folk pop hiphop',
    'Cross Stitch':      'folk techno pop',
    'Paper Cut':         'dubstep cinematic psy',
    'Paper Fan':         'pop folk trance',
    'Dot Matrix':        'electro synthwave hiphop',
    'Radar Sweep':       'industrial techno synthwave',
    'Phosphor Trace':    'industrial rock electro',
    'Glyph Ticker':      'industrial hiphop synthwave',
    'Segment Bars':      'electro rock synthwave',
    'Dither Plasma':     'dubstep industrial synthwave',
    'Vector Solids':     'synthwave electro hard',
    'Plotter Rose':      'techno ambient pop',
    'Pole Lines':        'techno industrial trance',
    'Murmuration':       'cinematic ambient dnb',
    'Sand Plate':        'industrial rock techno',
    'Filigree Fold':     'psy hard trance',
    'Maze Drift':        'dubstep industrial psy',
    'Compass Field':     'industrial dnb hard',
    // 1.13.1: made for the groups that were thin; two groups each, no third choice to fill up with
    'Chop Slices':       'dnb electro',
    'Reese Coil':        'dnb dubstep',
    'Strobe Ladders':    'dnb hard',
    'Stomp Marks':       'hard industrial',
    'Saw Wall':          'hard rock',
    'Stage Rig':         'rock pop',
    'Halo Rise':         'trance cinematic',
    'Confetti':          'pop house',
    // 1.14.0: lines that fall away into the distance
    'Frame Fall':        'techno electro',
    'Echo Well':         'trance psy',
    'Deep Fold':         'psy house',
    'Far Lines':         'synthwave dnb',
    'Comet Drain':       'ambient cinematic',
    // 1.15.0 (scenes-2.js)
    'Sky Burst':         'pop trance hard',
    'Jelly Drift':       'ambient cinematic pop',
    'Contour Map':       'techno ambient dnb',
    'Circuit Traces':    'electro techno industrial',
    'String Lights':     'pop folk house',
    'Zen Garden':        'ambient folk cinematic',
    'Wave Scales':       'house folk synthwave',
    'Afterburner':       'hard dnb trance',
    'Flight Deck':       'trance synthwave cinematic',
    'Convoy':            'cinematic synthwave techno',
    'Airlock':           'industrial dubstep techno',
    'Wormhole Transit':  'trance psy hard',
    'Wormhole Mouth':    'cinematic ambient trance',
    'Low Orbit':         'ambient cinematic synthwave',
    'Mandelbrot Dive':   'psy trance techno',
    'Julia Bloom':       'psy ambient trance',
  };
  const PENALTY = [0, 0.2, 0.4];
  const OWN = 'AtriHord - ';

  function at(style) {
    if (!style) return null;
    const s = String(style).split('---').pop().trim().toLowerCase();
    const f = family(s);
    return AT[s] || (f && FAM_AT[f]) || null;
  }
  const PRESET_FAMS = {};
  for (const [f, F] of Object.entries(FAMILIES)) for (const n of F.scenes) (PRESET_FAMS[n] || (PRESET_FAMS[n] = [])).push(f);
  function distance(p, name) {
    const own = name.startsWith(OWN) && PLACE[name.slice(OWN.length)];
    const fams = own ? own.split(' ') : PRESET_FAMS[name];
    if (!fams) return null;                                  // not placed: suits everything
    let best = Infinity;
    fams.forEach((f, i) => {
      const q = FAM_AT[f];
      let d = 0;
      for (let k = 0; k < q.length; k++) d += (p[k] - q[k]) * (p[k] - q[k]);
      best = Math.min(best, Math.sqrt(d) + (own ? PENALTY[Math.min(i, PENALTY.length - 1)] : 0));
    });
    return best;
  }
  // the groups a scene or preset is placed in, as labels, best first ([] = not placed)
  function groups(name) {
    const own = name.startsWith(OWN) && PLACE[name.slice(OWN.length)];
    return (own ? own.split(' ') : PRESET_FAMS[name] || []).map((f) => FAMILIES[f].label);
  }
  // The `count` of `names` nearest to the style, in the order given, plus those without a place.
  // No style, or one without a place: all of them.
  // With `limit` (a distance, see nearest()) only those no further away than that count, so the number follows how
  // many really fit - `count` is then the most, `min` the fewest (the nearest ones, when too few are within the limit).
  // Before 1.13.0 it was always the nearest `count`, which filled a thin genre up with scenes of far-away groups.
  function near(style, names, count, limit, min) {
    const p = at(style);
    if (!p) return names.slice();
    const placed = names.map((n) => [n, distance(p, n)]).filter((e) => e[1] != null).sort((a, b) => a[1] - b[1]);
    const fit = limit == null ? count : Math.max(min || 0, placed.filter((e) => e[1] <= limit + 1e-9).length);
    const keep = new Set(placed.slice(0, Math.min(count, fit)).map((e) => e[0]));
    return names.filter((n) => keep.has(n) || distance(p, n) == null);
  }
  // how far the nearest of `names` is from the style (Infinity: no style, no place, or none of them placed)
  function nearest(style, names) {
    const p = at(style);
    let best = Infinity;
    if (p) for (const n of names) { const d = distance(p, n); if (d != null && d < best) best = d; }
    return best;
  }

  const LISTED = new Set();
  for (const f of Object.values(FAMILIES)) for (const n of f.scenes) LISTED.add(n);

  // The scenes of a group, in the order given; a scene in no group (a new preset) suits every group.
  // Fewer than `min` (default 3) -> all of them.
  function pool(fam, names, min) {
    if (!fam || !FAMILIES[fam]) return names.slice();
    const want = FAMILIES[fam].scenes;
    const out = names.filter((n) => !LISTED.has(n) || want.includes(n));
    return out.length >= (min == null ? 3 : min) ? out : names.slice();
  }

  // Scenes that look alike (the same build: shapes drawn into a warped feedback picture) never follow each other in
  // a playlist: spread() takes them out of the list and puts them back evenly apart, the rest keeping its order.
  const ALIKE = [
    ['AtriHord - Ring Tunnel', 'AtriHord - Star Gate', 'AtriHord - Mandala Bloom', 'AtriHord - Pulse Field'],
    ['AtriHord - Frame Fall', 'AtriHord - Echo Well', 'AtriHord - Deep Fold', 'AtriHord - Far Lines', 'AtriHord - Comet Drain'],   // 1.14.0: the same build, turned round
  ];
  function spread(list) {
    let out = list.slice();
    for (const group of ALIKE) {
      const mem = out.filter((n) => group.includes(n));
      const rest = out.filter((n) => !group.includes(n));
      if (mem.length < 2 || rest.length < mem.length) continue;   // too few others to keep them apart (the list is a ring)
      for (let i = mem.length - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [mem[i], mem[j]] = [mem[j], mem[i]]; }
      out = rest;
      const gap = rest.length / mem.length;
      mem.forEach((n, j) => out.splice(Math.floor(j * gap) + j, 0, n));
    }
    return out;
  }

  window.VisGenres = { FAMILIES, family, pool, spread, near, nearest, at, distance, groups, styles: () => Object.keys(AT) };
})();
