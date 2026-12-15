"""Tests for vault_profile.py: the YAML-subset reader and the profile schema.

Run: python -m unittest discover -s tools -p "test_*.py"
"""
import tempfile
import unittest
from pathlib import Path

import vault_profile
from vault_profile import ProfileError, parse_profile, parse_yaml_subset

PROFILES = Path(vault_profile.__file__).resolve().parent.parent / "profiles"

MINIMAL = "profile: strict\nzones:\n  notes: notes\n"


def profile_text(**overrides):
    """Builds a valid profile text, replacing or adding top-level blocks named in overrides."""
    blocks = {
        "profile": "profile: strict\n",
        "zones": "zones:\n  inbox: inbox\n  notes: notes\n  archive: archive\n",
    }
    blocks.update(overrides)
    return "".join(text for text in blocks.values() if text)


class TestScalars(unittest.TestCase):
    def read(self, value):
        return parse_yaml_subset(f"key: {value}\n")["key"]

    def test_plain_words_are_strings(self):
        self.assertEqual(self.read("Writing Style"), "Writing Style")
        self.assertEqual(self.read("date-title"), "date-title")

    def test_null_spellings(self):
        for spelling in ("null", "Null", "NULL", "~", ""):
            with self.subTest(spelling=spelling):
                self.assertIsNone(self.read(spelling))

    def test_booleans_and_whole_numbers(self):
        self.assertIs(self.read("true"), True)
        self.assertIs(self.read("False"), False)
        self.assertEqual(self.read("30"), 30)
        self.assertEqual(self.read("-4"), -4)

    def test_yes_and_no_are_plain_strings_not_booleans(self):
        self.assertEqual(self.read("yes"), "yes")

    def test_double_quoted_text_keeps_escapes_and_a_hash(self):
        self.assertEqual(self.read('"a # b"'), "a # b")
        self.assertEqual(self.read(r'"say \"hi\""'), 'say "hi"')

    def test_single_quoted_text_doubles_its_quote(self):
        self.assertEqual(self.read("'it''s'"), "it's")

    def test_a_quoted_number_stays_text(self):
        self.assertEqual(self.read('"30"'), "30")

    def test_a_hash_glued_to_a_word_is_not_a_comment(self):
        self.assertEqual(self.read("C#"), "C#")

    def test_a_trailing_comment_is_dropped(self):
        self.assertEqual(self.read("notes   # the main drawer"), "notes")
        self.assertIsNone(self.read("null   # create when needed"))

    def test_comment_only_lines_and_blank_lines_are_skipped(self):
        data = parse_yaml_subset("# heading\n\nkey: 1\n   # indented comment\n")
        self.assertEqual(data, {"key": 1})

    def test_bom_and_crlf_are_tolerated(self):
        data = parse_yaml_subset("\ufeffa: 1\r\nb:\r\n  c: 2\r\n")
        self.assertEqual(data, {"a": 1, "b": {"c": 2}})


class TestLists(unittest.TestCase):
    def read(self, value):
        return parse_yaml_subset(f"key: {value}\n")["key"]

    def test_inline_list_of_words(self):
        self.assertEqual(self.read("[type, summary, created]"), ["type", "summary", "created"])

    def test_quoted_items_may_hold_commas(self):
        self.assertEqual(self.read('["a, b", \'c\']'), ["a, b", "c"])

    def test_empty_list_and_trailing_comma(self):
        self.assertEqual(self.read("[]"), [])
        self.assertEqual(self.read("[a, b,]"), ["a", "b"])

    def test_list_followed_by_a_comment(self):
        self.assertEqual(self.read("[a, b]  # see [x]"), ["a", "b"])

    def test_items_are_typed_like_scalars(self):
        self.assertEqual(self.read("[1, true, null, x]"), [1, True, None, "x"])

    def test_unclosed_list_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "not closed"):
            self.read("[a, b")

    def test_text_after_the_list_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "follows the closing"):
            self.read("[a] b")

    def test_nested_and_empty_items_are_refused(self):
        for text in ("[[a]]", "[a,,b]", "[,]"):
            with self.subTest(text=text), self.assertRaises(ProfileError):
                self.read(text)


class TestStructure(unittest.TestCase):
    def test_one_level_of_nesting(self):
        data = parse_yaml_subset("zones:\n  inbox: inbox\n  topics: null\nnames: title\n")
        self.assertEqual(data, {"zones": {"inbox": "inbox", "topics": None}, "names": "title"})

    def test_a_key_with_nothing_under_it_is_null(self):
        self.assertEqual(parse_yaml_subset("a:\nb: 1\n"), {"a": None, "b": 1})

    def test_a_comment_between_nested_lines_is_fine(self):
        data = parse_yaml_subset("zones:\n  a: 1\n  # note\n  b: 2\n")
        self.assertEqual(data["zones"], {"a": 1, "b": 2})

    def test_errors_carry_the_line_number_and_source(self):
        with self.assertRaisesRegex(ProfileError, r"my.yml:3: "):
            parse_yaml_subset("a: 1\nb: 2\nthis is not a key\n", "my.yml")

    def test_a_repeated_top_level_key_is_refused(self):
        with self.assertRaisesRegex(ProfileError, r":3: key `a` appears twice"):
            parse_yaml_subset("a: 1\nb: 2\na: 3\n")

    def test_a_repeated_nested_key_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "zones.inbox` appears twice"):
            parse_yaml_subset("zones:\n  inbox: a\n  inbox: b\n")

    def test_tab_indentation_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "tabs"):
            parse_yaml_subset("zones:\n\tinbox: a\n")

    def test_block_lists_are_refused_with_the_fix(self):
        with self.assertRaisesRegex(ProfileError, r"write the list as `\[a, b\]`"):
            parse_yaml_subset("required:\n  - type\n")

    def test_a_second_level_of_nesting_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "one level of nesting"):
            parse_yaml_subset("a:\n  b:\n    c: 1\n")

    def test_inconsistent_indentation_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "inconsistent indentation"):
            parse_yaml_subset("a:\n  b: 1\n    c: 2\n")

    def test_an_indented_line_under_a_value_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "no section above"):
            parse_yaml_subset("a: 1\n  b: 2\n")

    def test_a_line_without_a_colon_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "expected `key: value`"):
            parse_yaml_subset("just words\n")

    def test_a_colon_with_no_space_after_it_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "expected `key: value`"):
            parse_yaml_subset("a:b\n")

    def test_a_key_with_odd_characters_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "expected `key: value`"):
            parse_yaml_subset("my key: 1\n")

    def test_an_unclosed_quote_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "not closed"):
            parse_yaml_subset('a: "oops\n')

    def test_text_after_a_closing_quote_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "follows the closing quote"):
            parse_yaml_subset('a: "x" y\n')

    def test_an_unknown_escape_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "escape"):
            parse_yaml_subset(r'a: "C:\data"' + "\n")

    def test_an_unquoted_colon_space_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "quote it"):
            parse_yaml_subset("a: b: c\n")

    def test_a_value_that_starts_with_yaml_syntax_is_refused(self):
        for text in ("*alias", "&anchor", "!tag", "|", ">", "@x", "{a: b}"):
            with self.subTest(text=text), self.assertRaises(ProfileError):
                parse_yaml_subset(f"a: {text}\n")


class TestValidation(unittest.TestCase):
    def test_a_minimal_profile_gets_defaults(self):
        profile = parse_profile(MINIMAL)
        self.assertEqual((profile.name, profile.layout, profile.names), ("strict", "folders", "title"))
        self.assertEqual(profile.required, ("type", "summary", "created"))
        self.assertTrue(profile.pre_commit_lint and profile.retrieval and profile.fact_check)
        self.assertIsNone(profile.audit_days)
        self.assertIsNone(profile.style_note)

    def test_light_defaults_need_no_summary_and_turn_the_checks_off(self):
        profile = parse_profile("profile: light\nzones:\n  notes: Reference\n")
        self.assertEqual(profile.required, ("type", "created"))
        self.assertFalse(profile.pre_commit_lint or profile.retrieval or profile.fact_check)

    def test_explicit_values_override_the_defaults(self):
        profile = parse_profile(profile_text(
            names="names: date-title\n", layout="layout: hubs\n", style_note='style_note: "Writing Style"\n',
            checks="checks:\n  pre_commit_lint: false\n  audit_days: 14\n",
            tags="tags:\n  vocabulary: tags.txt\n", allowlist="allowlist: allow.txt\n",
            fields="fields:\n  required: [type, created]\n"))
        self.assertEqual((profile.names, profile.layout), ("date-title", "hubs"))
        self.assertFalse(profile.pre_commit_lint)
        self.assertEqual((profile.audit_days, profile.tags_vocabulary), (14, "tags.txt"))
        self.assertEqual((profile.style_note, profile.allowlist), ("Writing Style", "allow.txt"))
        self.assertEqual(profile.required, ("type", "created"))

    def test_zone_map_resolves_roles_to_folders_or_off(self):
        profile = parse_profile("profile: strict\nzones:\n  inbox: Inbox\n  notes: Reference\n  topics: null\n")
        self.assertEqual(profile.zone_folder("notes"), "Reference")
        self.assertIsNone(profile.zone_folder("topics"))
        self.assertIsNone(profile.zone_folder("sop"))
        self.assertEqual(profile.enabled_zones(), {"inbox": "Inbox", "notes": "Reference"})

    def test_enabled_zones_follow_the_schema_order_not_the_file_order(self):
        profile = parse_profile("profile: strict\nzones:\n  sop: s\n  archive: a\n  inbox: i\n  notes: n\n")
        self.assertEqual(list(profile.enabled_zones()), ["inbox", "notes", "archive", "sop"])

    def test_profile_is_required_and_must_be_known(self):
        with self.assertRaisesRegex(ProfileError, "`profile` is required"):
            parse_profile("zones:\n  notes: notes\n")
        with self.assertRaisesRegex(ProfileError, "`profile` must be one of light, strict"):
            parse_profile("profile: medium\nzones:\n  notes: notes\n")

    def test_zones_are_required_and_must_not_be_empty(self):
        with self.assertRaisesRegex(ProfileError, "`zones` is required"):
            parse_profile("profile: strict\n")
        with self.assertRaisesRegex(ProfileError, "`zones` is required"):
            parse_profile("profile: strict\nzones: null\n")

    def test_an_empty_zones_mapping_given_directly_is_refused_as_missing(self):
        with self.assertRaisesRegex(ProfileError, "`zones` is required"):
            vault_profile.build_profile({"profile": "strict", "zones": {}})

    def test_every_zone_off_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "every zone off"):
            parse_profile("profile: strict\nzones:\n  notes: null\n")

    def test_unknown_top_level_and_nested_keys_are_refused(self):
        with self.assertRaisesRegex(ProfileError, "unknown key `colour`"):
            parse_profile(MINIMAL + "colour: blue\n")
        with self.assertRaisesRegex(ProfileError, "unknown key `checks.speed`"):
            parse_profile(MINIMAL + "checks:\n  speed: 1\n")
        with self.assertRaisesRegex(ProfileError, "unknown key `fields.optional`"):
            parse_profile(MINIMAL + "fields:\n  optional: [a]\n")

    def test_unknown_zone_role_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "unknown zone `drafts`"):
            parse_profile("profile: strict\nzones:\n  notes: n\n  drafts: d\n")

    def test_layout_and_names_must_be_known(self):
        with self.assertRaisesRegex(ProfileError, "`layout` must be one of folders, hubs"):
            parse_profile(MINIMAL + "layout: tree\n")
        with self.assertRaisesRegex(ProfileError, "`names` must be one of title, date-title"):
            parse_profile(MINIMAL + "names: kebab\n")

    def test_folder_names_must_be_one_plain_folder(self):
        for bad in ("a/b", "a\\\\b", "..", "_hidden", ".git", "c:x", "a*", '" lead"'):
            with self.subTest(folder=bad), self.assertRaisesRegex(ProfileError, "`zones.notes`"):
                parse_profile(f"profile: strict\nzones:\n  notes: {bad}\n")

    def test_folder_must_be_text(self):
        for bad in ("5", "true"):
            with self.subTest(value=bad), self.assertRaisesRegex(ProfileError, "folder name or null"):
                parse_profile(f"profile: strict\nzones:\n  notes: {bad}\n")

    def test_two_roles_may_not_share_a_folder_even_in_another_case(self):
        with self.assertRaisesRegex(ProfileError, "same folder"):
            parse_profile("profile: strict\nzones:\n  inbox: notes\n  notes: Notes\n")

    def test_required_fields_must_be_a_list_of_names_including_type_and_created(self):
        cases = {
            "fields:\n  required: summary\n": "must be a list",
            "fields:\n  required: []\n": "must be a list",
            "fields:\n  required: [type, Created]\n": "not a lowercase field name",
            "fields:\n  required: [type, summary]\n": "missing created",
            "fields:\n  required: [created, summary]\n": "missing type",
            "fields:\n  required: [type, type, created]\n": "twice",
        }
        for block, message in cases.items():
            with self.subTest(block=block), self.assertRaisesRegex(ProfileError, message):
                parse_profile(MINIMAL + block)

    def test_extra_required_fields_are_kept_in_order(self):
        profile = parse_profile(MINIMAL + "fields:\n  required: [type, created, summary, keys]\n")
        self.assertEqual(profile.required, ("type", "created", "summary", "keys"))

    def test_checks_must_be_booleans_and_a_whole_number_of_days(self):
        for block in ("checks:\n  retrieval: yes\n", "checks:\n  pre_commit_lint: 1\n", "checks:\n  fact_check: maybe\n"):
            with self.subTest(block=block), self.assertRaisesRegex(ProfileError, "must be true or false"):
                parse_profile(MINIMAL + block)
        for days in ("soon", "0", "-3", "true", '"30"'):
            with self.subTest(days=days), self.assertRaisesRegex(ProfileError, "audit_days"):
                parse_profile(MINIMAL + f"checks:\n  audit_days: {days}\n")

    def test_text_or_null_keys_reject_other_types(self):
        for block in ("style_note: 5\n", "allowlist: [a]\n", "tags:\n  vocabulary: true\n"):
            with self.subTest(block=block), self.assertRaisesRegex(ProfileError, "must be text or null"):
                parse_profile(MINIMAL + block)

    def test_a_section_given_as_a_scalar_is_refused(self):
        with self.assertRaisesRegex(ProfileError, "must hold indented"):
            parse_profile(MINIMAL + "checks: 5\n")

    def test_profile_error_is_a_value_error_naming_the_source(self):
        with self.assertRaises(ValueError) as caught:
            parse_profile("profile: nope\nzones:\n  notes: n\n", "my-vault.yml")
        self.assertIn("my-vault.yml", str(caught.exception))


class TestFiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_load_profile_reads_a_file(self):
        path = self.dir / "p.yml"
        path.write_text(MINIMAL, encoding="utf-8")
        self.assertEqual(vault_profile.load_profile(path).source, str(path))

    def test_a_missing_file_is_a_profile_error_naming_it(self):
        with self.assertRaisesRegex(ProfileError, "nope.yml.*cannot read"):
            vault_profile.load_profile(self.dir / "nope.yml")

    def test_a_non_utf8_file_is_a_profile_error(self):
        path = self.dir / "p.yml"
        path.write_bytes(b"profile: strict\nstyle_note: \xff\xfe\n")
        with self.assertRaisesRegex(ProfileError, "not valid UTF-8"):
            vault_profile.load_profile(path)

    def test_a_bad_value_names_the_file(self):
        path = self.dir / "p.yml"
        path.write_text("profile: nope\nzones:\n  notes: n\n", encoding="utf-8")
        with self.assertRaisesRegex(ProfileError, "p.yml"):
            vault_profile.load_profile(path)

    def test_find_profile_prefers_the_named_file_then_the_vault_file_then_the_example(self):
        self.assertEqual(vault_profile.find_profile(self.dir), vault_profile.DEFAULT_PROFILE)
        (self.dir / ".vault-kit.yml").write_text(MINIMAL, encoding="utf-8")
        self.assertEqual(vault_profile.find_profile(self.dir), self.dir / ".vault-kit.yml")
        self.assertEqual(vault_profile.find_profile(self.dir, Path("other.yml")), Path("other.yml"))

    def test_the_default_profile_is_the_strict_example(self):
        self.assertEqual(vault_profile.DEFAULT_PROFILE.name, "strict.yml")
        self.assertTrue(vault_profile.DEFAULT_PROFILE.is_file())

    def test_resolve_vault_follows_discovery_order(self):
        explicit = self.dir / "explicit"
        obsidian_cwd = self.dir / "obs"
        (obsidian_cwd / ".obsidian").mkdir(parents=True)
        profile_cwd = self.dir / "prof"
        profile_cwd.mkdir()
        (profile_cwd / ".vault-kit.yml").write_text(MINIMAL, encoding="utf-8")
        plain_cwd = self.dir / "plain"
        plain_cwd.mkdir()
        from_env = self.dir / "env-vault"
        from_cfg = self.dir / "cfg-vault"
        cfg = self.dir / "config.yml"
        cfg.write_text(f"vault: {from_cfg.as_posix()}\n", encoding="utf-8")

        self.assertEqual(vault_profile.resolve_vault(explicit, obsidian_cwd, {"VAULT_KIT_VAULT": str(from_env)}, cfg), explicit)
        self.assertEqual(vault_profile.resolve_vault(None, obsidian_cwd, {"VAULT_KIT_VAULT": str(from_env)}, cfg), obsidian_cwd)
        self.assertEqual(vault_profile.resolve_vault(None, profile_cwd, {"VAULT_KIT_VAULT": str(from_env)}, cfg), profile_cwd)
        self.assertEqual(vault_profile.resolve_vault(None, plain_cwd, {"VAULT_KIT_VAULT": str(from_env)}, cfg), from_env)
        self.assertEqual(vault_profile.resolve_vault(None, plain_cwd, {}, cfg), from_cfg)
        self.assertEqual(vault_profile.resolve_vault(None, plain_cwd, {}, self.dir / "missing.yml"), plain_cwd)

    def test_warn_root_files_defaults_by_profile_and_can_be_overridden(self):
        self.assertTrue(parse_profile("profile: strict\nzones:\n  notes: notes\n").warn_root_files)
        self.assertFalse(parse_profile("profile: light\nzones:\n  notes: Reference\n").warn_root_files)
        self.assertFalse(parse_profile("profile: strict\nzones:\n  notes: notes\nchecks:\n  warn_root_files: false\n").warn_root_files)
        self.assertTrue(parse_profile("profile: light\nzones:\n  notes: Reference\nchecks:\n  warn_root_files: true\n").warn_root_files)


class TestExampleProfiles(unittest.TestCase):
    def test_every_profile_in_the_profiles_folder_loads(self):
        files = sorted(PROFILES.glob("*.yml"))
        self.assertGreaterEqual(len(files), 3)
        for path in files:
            with self.subTest(profile=path.name):
                profile = vault_profile.load_profile(path)
                self.assertIn(profile.name, vault_profile.PROFILES)
                self.assertTrue(profile.enabled_zones())

    def test_light_and_strict_examples_carry_their_documented_fields(self):
        light = vault_profile.load_profile(PROFILES / "light.yml")
        strict = vault_profile.load_profile(PROFILES / "strict.yml")
        self.assertEqual(light.required, ("type", "created"))
        self.assertEqual(strict.required, ("type", "summary", "created"))
        self.assertEqual(light.enabled_zones(), {"inbox": "Inbox", "notes": "Reference", "someday": "Someday",
                                                 "archive": "Archive"})
        self.assertEqual(strict.enabled_zones(), {"inbox": "inbox", "notes": "notes", "archive": "archive"})

    def test_the_architect_example_turns_the_extra_zones_on(self):
        profile = vault_profile.load_profile(PROFILES / "example-vault.yml")
        self.assertEqual(set(profile.enabled_zones()),
                         {"inbox", "notes", "archive", "topics", "systems", "sop", "guidance"})
        self.assertEqual(profile.style_note, "Writing Style")


if __name__ == "__main__":
    unittest.main()
