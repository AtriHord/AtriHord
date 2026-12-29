#!/bin/bash
# Runs every server harness against a staged server.py, on the media VM.
#
#   bash run_all.sh <stage dir>
#
# <stage dir> holds the server.py to test, plus the modules the harnesses import
# from next to it (media_ai.py, media_faces.py, media_indexer.py -
# copied from production when they are not part of the change). The harnesses load functions out of the
# staged server.py's AST and fake everything outside it, so nothing here touches
# the live library, the vision worker or the running service.
#
# live_check.py is not run: it is a read-only diagnostic on the REAL library,
# for when something looks wrong in production (see its docstring).
# vision_lock_check.py, vision_gpu_check.py and vision_names_check.py are not run either: they test vision_worker.py, on the
# vision host, and would import the staged server.py as if it were the worker.
set -u
STAGE=$(realpath "$1")
APP=${ATRIHORD_DIR:?set ATRIHORD_DIR to the app folder}
HERE=$(cd "$(dirname "$0")" && pwd)
for m in media_ai.py media_faces.py media_indexer.py youtube_music_extractor.py cover_frames.py music_names.py recent_media_store.py \
         post_stitch.py chromaprint.py image_dedup.py face_vectors.py video_trim.py media_tracks.py gpu_control.py stereo_names.py image_search.py search_order.py media_dimensions.py module_host.py module_manager.py module_setup.py worker_features.py atri_ed25519.py core_update.py; do
    [ -f "$STAGE/$m" ] || cp -p "$APP/$m" "$STAGE/$m"
done
# Harnesses of modules that are in the repo but not deployed (yet): they test the module
# itself, so with no copy in the stage or the app folder there is nothing to run.
# Deploy the module and it is checked from then on.
UNDEPLOYED="install_version_check.py:install_version.py replica_check.py:modules/replica/module.json watch_check.py:modules/watch/module.json watch_metadata_check.py:modules/watch/module.json watch_skip_check.py:modules/watch/module.json vr_share_check.py:vr_share.py phone_ingest_check.py:phone_ingest.py media_tracks_check.py:media_tracks.py restart_check.py:graceful_restart.py party_check.py:modules/party/module.json stereo3d_check.py:modules/stereo3d/module.json favorites3d_check.py:modules/stereo3d/module.json interp_server_check.py:modules/interp/module.json trim_redo_check.py:modules/interp/module.json upscale_module_check.py:modules/upscale/module.json upscale_limit_check.py:modules/upscale/module.json upscale_grain_check.py:modules/upscale/module.json upscale_ready_check.py:modules/upscale/module.json cover_server_check.py:modules/upscale/module.json shareup_server_check.py:modules/upscale/module.json modelpick_server_check.py:modules/upscale/module.json modeloverride_server_check.py:modules/upscale/module.json photomodel_server_check.py:modules/upscale/module.json review_check.py:modules/review/module.json downloads_check.py:modules/downloads/module.json ytdlp_skips_check.py:modules/downloads/module.json task_retention_check.py:modules/downloads/module.json state_save_check.py:modules/downloads/module.json tool_health_check.py:modules/downloads/module.json tool_updater_check.py:modules/downloads/module.json instagram_check.py:modules/downloads/module.json dual_check.py:modules/downloads/module.json dedup_check.py:modules/downloads/module.json music_check.py:modules/downloads/module.json songcovers_check.py:modules/downloads/module.json settings_server_check.py:modules/downloads/module.json sync_module_check.py:modules/sync/module.json pixiv_follow_check.py:modules/sync/module.json pixiv_tag_sync_check.py:modules/sync/module.json music_site_check.py:modules/music/module.json music_check.py:modules/music/module.json music_search_check.py:modules/music/module.json music_titles_check.py:modules/music/module.json listened_check.py:modules/music/module.json loudness_check.py:modules/music/module.json target_lufs_check.py:modules/music/module.json songcovers_check.py:modules/music/module.json song_merge_check.py:modules/music/module.json song_merge_plan_check.py:modules/music/module.json genre_map_check.py:modules/music/module.json genre_server_check.py:modules/music/module.json bridge_download_check.py:modules/music/module.json beatsaber_gen_check.py:modules/music/module.json beatsaber_levels_check.py:modules/music/module.json emoji_check.py:modules/emoji/module.json"
fail=0
for check in "$HERE"/*_check.py; do
    name=$(basename "$check")
    [ "$name" = live_check.py ] && continue
    [ "$name" = vision_lock_check.py ] && continue
    [ "$name" = vision_gpu_check.py ] && continue
    [ "$name" = vision_names_check.py ] && continue
    skip=0
    for pair in $UNDEPLOYED; do
        if [ "${pair%%:*}" = "$name" ] && [ ! -f "$STAGE/${pair##*:}" ] && [ ! -f "$APP/${pair##*:}" ]; then
            printf '%-28s skipped: %s is not deployed
' "$name" "${pair##*:}"; skip=1
        fi
    done
    [ "$skip" = 1 ] && continue
    # writeguard.py refuses every write into $APP and turns it into a FAIL line:
    # a harness once rewrote the live config.json through a resolved CONFIG.
    # PYTHONPATH: a harness that only looks into $APP still finds a module that is new in the stage.
    out=$(cd "$APP" && LIVE_DIR="$APP" PYTHONPATH="$STAGE" timeout 600 "$APP/venv/bin/python" "$HERE/writeguard.py" "$check" "$STAGE/server.py" 2>&1)
    printf '%-28s %3d pass, %d fail\n' "$name" "$(grep -c '^PASS' <<<"$out")" "$(grep -c '^FAIL' <<<"$out")"
    if ! grep -q '^ALL PASS' <<<"$out" || grep -q '^FAIL' <<<"$out"; then
        grep '^FAIL' <<<"$out" | head -5 | sed 's/^/    /'
        tail -3 <<<"$out" | sed 's/^/    /'
        fail=1
    fi
done
exit $fail
