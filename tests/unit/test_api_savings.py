"""The Manager asks the MaxPkg service as little as it can: automatic checks once a day (an hour after a failed one),
catalog pages and collections from memory for a while, package details on disk for a day, no search for one letter or
the same words, and a User-Agent that names the Manager. A real Runtime in a temporary folder with a fake network;
no window opens. The Qt tests run inside 3ds Max through tests/run_unit.py and wherever Qt is installed."""

import datetime
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path

from maxpkg_runtime.domain import api, schedule

try:
    from maxpkg_runtime.qt_compat import QtCore, QtWidgets
    from maxpkg_runtime.domain.packages import Package
    from maxpkg_runtime.services import max_api
    from maxpkg_runtime.services import runtime as runtime_module
    from maxpkg_runtime.ui.manager_window import search_to_send
except ImportError:
    QtCore = None

ROOT = Path(__file__).resolve().parents[2]
GUID = "11111111-2222-3333-4444-555555555555"
NOW = datetime.datetime(2026, 12, 4, 12, 0, 0)


def stamp(hours_ago):
    return schedule.now_stamp(NOW - datetime.timedelta(hours=hours_ago))


class ScheduleTests(unittest.TestCase):
    def test_once_a_day(self):
        self.assertTrue(schedule.check_due("", "", 24, NOW))  # never checked
        self.assertFalse(schedule.check_due(stamp(2), stamp(2), 24, NOW))
        self.assertTrue(schedule.check_due(stamp(25), stamp(25), 24, NOW))

    def test_a_failed_check_waits_an_hour(self):
        self.assertFalse(schedule.check_due(stamp(30), stamp(0.5), 24, NOW))  # tried half an hour ago, failed
        self.assertTrue(schedule.check_due(stamp(30), stamp(1.5), 24, NOW))

    def test_a_wrong_clock_never_stops_the_checks(self):
        self.assertTrue(schedule.check_due(stamp(-48), stamp(-48), 24, NOW))  # times in the future
        self.assertTrue(schedule.check_due("garbage", "garbage", 24, NOW))

    def test_fresh(self):
        self.assertTrue(schedule.fresh(100.0, 100.0 + schedule.CATALOG_SECONDS - 1, schedule.CATALOG_SECONDS))
        self.assertFalse(schedule.fresh(100.0, 100.0 + schedule.CATALOG_SECONDS, schedule.CATALOG_SECONDS))
        self.assertFalse(schedule.fresh(None, 100.0, schedule.CATALOG_SECONDS))

    def test_larger_catalog_pages(self):
        fields = dict(api.catalog_request(2027, "2.1.9").fields)
        self.assertEqual(fields["pageSize"], "60")


def _from_this_repository():
    """run_unit.py imports this repository's modules; never patch the ones of a running Package Manager."""
    module = os.path.normcase(str(Path(runtime_module.__file__).resolve()))
    return module.startswith(os.path.normcase(str(ROOT)) + os.sep)


class FakeNetwork:
    """Keeps every request; the test answers them."""

    stopped = False
    user_agent = ""

    def __init__(self):
        self.posts = []  # [request, parse, on_done]
        self.downloads = []

    def post(self, endpoint, request, parse, on_done):
        self.posts.append([request, parse, on_done])
        return len(self.posts)

    def download(self, url, target, on_done, max_bytes=0):
        self.downloads.append(url)
        return len(self.downloads)

    def forget(self, ticket):
        pass

    def stop(self):
        self.stopped = True

    def actions(self):
        return [request.action for request, _parse, _done in self.posts]

    def answer(self, text, index=-1):
        request, parse, on_done = self.posts[index]
        on_done(parse(text), None)

    def fail(self, index=-1):
        request, parse, on_done = self.posts[index]
        on_done(None, OSError("offline"))


CATALOG = """[meta]
Success=true
[catalog]
Page=1
PageSize=60
TotalItems=1
TotalPages=1
[package_1]
Guid={guid}
Name=Tool
Version=1.2.0
"""
COLLECTIONS = "[meta]\nSuccess=true\n[collections]\nFeaturedCount=0\nCount=0\n"
CATEGORIES = "[meta]\nSuccess=true\n[categories]\nCount=0\n"
DETAILS = "[meta]\nSuccess=true\n[package]\nGuid={guid}\nName=Tool\nVersion={version}\nFullDescription=Hello\n"


@unittest.skipIf(QtCore is None, "Qt is not available")
class RuntimeSavingsTests(unittest.TestCase):
    def setUp(self):
        if not _from_this_repository():
            self.skipTest("the maxpkg_runtime modules are not this repository's (run tests/run_unit.py)")
        # A QApplication, not a QCoreApplication: the widget tests that run after this one need it.
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["maxpkg-tests"])
        self.base = Path(tempfile.mkdtemp(prefix="maxpkg-savings-"))
        self.temp = self.base / "max-temp"
        self.temp.mkdir()
        originals = (max_api.get_dir, max_api.max_year)
        max_api.get_dir = lambda name: str(self.temp) if name == "temp" else ""
        max_api.max_year = lambda: 2027
        self.addCleanup(lambda: (setattr(max_api, "get_dir", originals[0]), setattr(max_api, "max_year", originals[1])))
        self.clock = [1000.0]
        real_monotonic = runtime_module.time.monotonic
        runtime_module.time.monotonic = lambda: self.clock[0]
        self.addCleanup(lambda: setattr(runtime_module.time, "monotonic", real_monotonic))
        self.runtime = self.start_runtime()
        self.addCleanup(lambda: shutil.rmtree(str(self.base), ignore_errors=True))

    def start_runtime(self):
        """A Runtime as at a 3ds Max start (a second call is a restart: same settings and disk copies)."""
        runtime = runtime_module.Runtime(self.base, "2.1.9", "stable")
        self.user_agent = runtime.network.user_agent
        runtime.network.stop()
        runtime.network = self.network = FakeNetwork()
        self.addCleanup(runtime.deleteLater)
        self.addCleanup(runtime.stop)
        return runtime

    # --- User-Agent -----------------------------------------------------------------------------------------------
    def test_the_user_agent_names_the_manager_and_3ds_max(self):
        self.assertEqual(self.user_agent, "MaxPkg-Manager/2.1.9 (3ds Max 2027)")

    # --- update checks --------------------------------------------------------------------------------------------
    def test_the_automatic_package_check_runs_once_a_day(self):
        runtime = self.runtime
        runtime.packages = [Package(guid=GUID, name="Tool", version="1.0.0")]
        self.assertTrue(runtime.automatic_check_due())
        runtime.check_updates(manual=False)
        self.assertEqual(self.network.actions(), ["updates"])
        self.network.answer("[meta]\nSuccess=true\n")
        self.assertFalse(runtime.automatic_check_due())  # the same day, also after a restart
        self.assertFalse(self.start_runtime().automatic_check_due())

    def test_a_failed_check_is_not_repeated_within_the_hour(self):
        runtime = self.runtime
        runtime.packages = [Package(guid=GUID, name="Tool", version="1.0.0")]
        runtime.check_updates(manual=False)
        self.network.fail()
        self.assertFalse(runtime.automatic_check_due())
        runtime.settings.last_package_attempt_utc = schedule.now_stamp(
            schedule.utc_now() - datetime.timedelta(hours=1, minutes=5))
        self.assertTrue(runtime.automatic_check_due())

    def test_check_updates_by_hand_asks_at_once(self):
        runtime = self.runtime
        runtime.packages = [Package(guid=GUID, name="Tool", version="1.0.0")]
        runtime.check_updates(manual=False)
        self.network.answer("[meta]\nSuccess=true\n")
        runtime.check_updates(manual=True)
        self.assertEqual(self.network.actions(), ["updates", "updates"])

    def test_the_manager_looks_for_its_own_update_once_a_day(self):
        updater = self.runtime.self_update
        self.assertTrue(updater.check_due())
        updater.check()
        self.assertFalse(updater.check_due())  # tried just now
        settings = self.runtime.settings
        settings.last_runtime_check_utc = settings.last_runtime_attempt_utc = schedule.now_stamp(
            schedule.utc_now() - datetime.timedelta(hours=3))
        self.assertFalse(updater.check_due())  # checked three hours ago
        settings.last_runtime_check_utc = settings.last_runtime_attempt_utc = schedule.now_stamp(
            schedule.utc_now() - datetime.timedelta(hours=25))
        self.assertTrue(updater.check_due())

    # --- collections, categories, catalog ------------------------------------------------------------------------
    def test_collections_and_categories_once_per_half_hour(self):
        runtime = self.runtime
        runtime.load_collections()
        self.network.answer(COLLECTIONS, 0)
        self.network.answer(CATEGORIES, 1)
        runtime.load_collections()  # the window opened again
        self.assertEqual(self.network.actions(), ["collections", "categories"])
        self.clock[0] += schedule.COLLECTIONS_SECONDS + 1
        runtime.load_collections()
        self.assertEqual(len(self.network.posts), 4)
        runtime.load_collections(force=True)  # Refresh
        self.assertEqual(len(self.network.posts), 6)

    def test_a_catalog_page_seen_in_the_last_ten_minutes_comes_from_memory(self):
        runtime = self.runtime
        runtime.browse()
        self.network.answer(CATALOG.format(guid=GUID))
        first = runtime.query.copy()
        newest = first.copy()
        newest.sort = "newest"
        runtime.browse(newest)
        self.network.answer(CATALOG.format(guid=GUID))
        runtime.browse(first)  # back to the first list
        self.assertEqual(len(self.network.posts), 2)
        self.assertFalse(runtime.catalog.loading)
        self.assertEqual(runtime.catalog.page.packages[0].guid, GUID)
        runtime.browse(force=True)  # Refresh
        self.assertEqual(len(self.network.posts), 3)
        self.network.answer(CATALOG.format(guid=GUID))
        self.clock[0] += schedule.CATALOG_SECONDS + 1
        runtime.browse(newest)
        self.assertEqual(len(self.network.posts), 4)

    def test_a_failed_catalog_page_is_not_kept(self):
        runtime = self.runtime
        runtime.browse()
        self.network.fail()
        runtime.browse()
        self.assertEqual(len(self.network.posts), 2)

    # --- details --------------------------------------------------------------------------------------------------
    def details_once(self, runtime, version="1.2.0", shown=None):
        package = Package(guid=GUID, name="Tool", version=shown or version)
        result = runtime.load_details(package)
        if result is None and self.network.posts and self.network.posts[-1][0].action == "packages/details":
            self.network.answer(DETAILS.format(guid=GUID, version=version))
        return result

    def test_details_are_kept_on_disk_for_a_day(self):
        self.details_once(self.runtime)
        self.assertEqual(self.network.actions(), ["packages/details"])
        restarted = self.start_runtime()
        kept = self.details_once(restarted)
        self.assertIsNotNone(kept)  # shown at once, from the disk copy
        self.assertEqual(kept.full_description, "Hello")
        self.assertEqual(self.network.actions(), [])

    def test_details_older_than_a_day_are_asked_again(self):
        self.details_once(self.runtime)
        copy = self.runtime._details_file(GUID.lower(), 2027)
        old = time.time() - schedule.DETAILS_SECONDS - 60
        os.utime(copy, (old, old))
        restarted = self.start_runtime()
        self.details_once(restarted)
        self.assertEqual(self.network.actions(), ["packages/details"])

    def test_a_newer_version_in_the_catalog_asks_again(self):
        self.details_once(self.runtime, version="1.2.0")
        restarted = self.start_runtime()
        self.details_once(restarted, version="1.3.0", shown="1.3.0")
        self.assertEqual(self.network.actions(), ["packages/details"])
        self.assertEqual(restarted.details[GUID.lower()].version, "1.3.0")

    def test_offline_an_old_copy_is_better_than_nothing(self):
        self.details_once(self.runtime)
        copy = self.runtime._details_file(GUID.lower(), 2027)
        old = time.time() - schedule.DETAILS_SECONDS - 60
        os.utime(copy, (old, old))
        restarted = self.start_runtime()
        restarted.load_details(Package(guid=GUID, name="Tool", version="1.2.0"))
        self.network.fail()
        self.assertEqual(restarted.details[GUID.lower()].full_description, "Hello")

    def test_old_copies_are_pruned(self):
        self.details_once(self.runtime)
        copy = self.runtime._details_file(GUID.lower(), 2027)
        old = time.time() - 8 * 86400
        os.utime(copy, (old, old))
        self.assertEqual(self.runtime.prune_details(), 1)
        self.assertFalse(os.path.exists(copy))

    # --- search ---------------------------------------------------------------------------------------------------
    def test_search_sends_nothing_for_one_letter_or_the_same_words(self):
        self.assertIsNone(search_to_send("", "g"))
        self.assertEqual(search_to_send("", "gl"), "gl")
        self.assertIsNone(search_to_send("glb", " glb "))
        self.assertEqual(search_to_send("glb", ""), "")  # an empty box shows everything again
        self.assertIsNone(search_to_send("", ""))


if __name__ == "__main__":
    unittest.main()
