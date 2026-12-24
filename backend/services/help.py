"""/help: everything JARVIS can do, with something to say for each.

One list for the screen, the public edition and the Discord bot. Every line
is tied to the tool that does it, so the list only ever shows what this copy
of JARVIS really has: a line whose tool isn't installed is left out, and one
whose permission is switched off says which switch turns it on.

"/help" is the overview: each area, what it covers, and two things to try.
"/help <area>" ("/help discord", "/help email") lists everything in it.
"""
from __future__ import annotations

import re
from typing import Any, List, NamedTuple, Optional, Tuple


class Line(NamedTuple):
    say: str          # something to say that really works
    what: str         # what it does, briefly
    tool: str         # the tool that does it: no tool, no line


class Section(NamedTuple):
    key: str
    title: str
    aliases: Tuple[str, ...]
    summary: str                      # what the area covers, for the overview
    lines: Tuple[Line, ...]
    needs: str = ""                   # a tool without which the whole area is left out


SECTIONS: Tuple[Section, ...] = (
    Section('brain', 'Your second brain', ('brain', 'second brain', 'notes', 'note', 'ideas', 'todo', 'to-do', 'todos',
                                           'plate', 'journal', 'brief', 'morning brief', 'search', 'find',
                                           'search everything'),
            'note anything in one breath, find it again (or search everything at once), keep track of what you '
            'need to do, and a daily brief', (
        Line('note: the spare key is under the blue pot', 'kept at once, tagged and linked to people and projects', 'capture'),
        Line('idea: an app that sorts my socks', 'ideas, kept apart so they come back up', 'capture'),
        Line('I need to email the landlord tomorrow at 3', 'onto your plate, with a reminder when a time is said', 'capture'),
        Line('brain dump: call the bank; buy milk; idea: a games podcast', 'many thoughts at once, each filed as what it is', 'capture'),
        Line('what did I say about the spare key?', 'answers from your notes, to-dos, memories and past chats, with dates', 'ask_brain'),
        Line('search everything for passport', 'one search across past chats, notes, memory, research, checklists, '
             'reminders, calendar, contacts, tasks and files (Ctrl+K searches it as you type)', 'search_everything'),
        Line('where did I mention the landlord?', 'the same search, grouped by where it was found', 'search_everything'),
        Line("what's on my plate?", 'everything you said you need to do', 'open_loops'),
        Line('done with the landlord email', 'ticks it off (“drop …” to let it go)', 'close_loop'),
        Line('good morning', 'your brief: weather, calendar, reminders, your plate, a note worth a second look', 'brain_brief'),
        Line('wrap up my day', "the day's wrap-up, kept as your journal", 'brain_brief'),
        Line('goodnight', 'saves open work, sets your alarm and dims the screen (“goodnight, shut down” turns the PC off)', 'goodnight'),
        Line('wake me up at 7 on weekdays', 'an alarm with the weather, your day and a song (“wake me up with” a song)', 'wake_alarm'),
        Line('send my morning brief at 7am', 'the brief comes by itself every day (evening wrap-up at 9pm, with only what changed since the night before; review on Sundays)', 'brain_rhythm'),
    )),
    Section('lookup', 'Ask and look things up', ('ask', 'look up', 'lookups', 'facts', 'web', 'weather'),
            "today's facts with sources, web search, weather, units and currency, world clock, Wikipedia, definitions, maths, dice", (
        Line("who's projected to win tonight's game?", "today's facts, read from the day's articles, with sources", 'live_lookup'),
        Line('search the web for cheap flights to Denver', 'a web search', 'web_search'),
        Line('what does your filter block?', 'the web content filter and how strict it is', 'content_filter'),
        Line('turn on the gambling filter', 'block another kind of site; turning one off asks first', 'content_filter'),
        Line('make the filter strict', 'light, standard or strict; going down a level asks first', 'content_filter'),
        Line('weather in Chicago', 'conditions and the forecast', 'weather'),
        Line('my city is Chicago', 'the city “what’s the weather” and the weather widget use', 'weather_place'),
        Line('70 F in C', 'unit conversions', 'convert_units'),
        Line('50 dollars in euros', 'currency, at the published rate', 'convert_currency'),
        Line('time in Tokyo', 'the time anywhere', 'world_clock'),
        Line('tell me about the Eiffel Tower', 'a Wikipedia summary', 'wikipedia_lookup'),
        Line('define serendipity', "a word's meaning", 'define_word'),
        Line("what's 15% of 240?", 'exact maths', 'calculate'),
        Line('why does a pendulum swing slower on the Moon?', 'physics goes to the physics model, and JARVIS says so', 'ask_specialist'),
        Line('what size beam do I need for a 12 foot span?', 'engineering goes to the engineering model: numbers, units, a safety margin', 'ask_specialist'),
        Line('roll two dice', 'coin flips, dice and random picks', 'flip_coin_roll_dice'),
    )),
    Section('directions', 'Directions and navigation',
            ('directions', 'navigate', 'navigation', 'map', 'maps', 'route', 'drive', 'driving', 'gps'),
            "driving routes on OpenStreetMap, with live spoken turn-by-turn on your phone", (
        Line('directions to the airport', 'asks where from, then shows the route and every turn', 'get_directions'),
        Line('navigate to Central Park from here', "from this device's GPS (the phone needs https for GPS)",
             'get_directions'),
        Line('save home as 12 High Street, Leeds', 'a saved place (home, work, or any name), kept encrypted', 'save_place'),
        Line('directions home', 'uses the address you saved; “forget my home address” removes it', 'get_directions'),
        Line('how long to get to the airport?', 'the drive time and route', 'get_directions'),
        Line('open directions', 'type a start and a destination yourself', 'navigation_view'),
        Line('stop navigation', 'ends live navigation', 'navigation_view'),
    )),
    Section('research', 'Research', ('research', 'report', 'study', 'fact check', 'claim', 'spreadsheet',
                                     'excel', 'csv'),
            "long research reports with sources and what's next, a quick answer, checking a claim, spreadsheets "
            "worked out exactly, and the research you've already done", (
        Line('is it true that bananas are berries?', 'each source judged with its own words: supported, '
             'contradicted, disagreeing or unclear', 'check_claim'),
        Line('what did I spend most on in budget.xlsx?', 'the sums are done in code, not guessed, and it says '
             'how many rows', 'analyse_spreadsheet'),
        Line('what did my research say about heat pumps?', 'searches the research already done', 'search_research'),
        Line('save the research on heat pumps as a file', 'a Markdown file with its sources, in '
             'Documents\\JARVIS Research', 'export_research'),
        Line('research Switch 2 emulators for Android', "15 to 20 minutes of reading, then a report with sources and what's next", 'research_topic'),
        Line('quick research on tide times', 'a few minutes, a short answer', 'quick_research'),
        Line('stop the research', 'stops it', 'stop_task'),
        Line('research AI news every Monday at 9 and tell me what changed',
             'research on a schedule, reporting only what changed since last time', 'watch_topic'),
        Line('what topics are you watching?', 'the scheduled research', 'list_research_watches'),
        Line('stop watching AI news', 'ends a scheduled research', 'stop_research_watch'),
    )),
    Section('apps', 'Using your apps', ('apps', 'app control', 'click', 'type', 'windows', 'workflow', 'workflows'),
            'read, click and type in your other apps, and move things between them', (
        Line('what windows are open?', 'every app window open now', 'app_windows'),
        Line("what's in my Notepad window?", "an app's buttons, fields and text", 'app_read'),
        Line('click Save in Notepad', 'presses a button or menu item by its name (asks first for send, delete, buy…)', 'app_click'),
        Line('type hello there into Notepad', 'types into a field or the main text area (never passwords)', 'app_type'),
        Line('press ctrl+s in Notepad', 'keys and shortcuts', 'app_keys'),
        Line('copy the selection from Chrome into Word', 'moves text between apps', 'app_copy_between'),
        Line('in the test pad, put Ada in the Name box and press Say hello', 'a job of several steps in another app: look, act, check, until it is done', 'use_app'),
    )),
    Section('screen', 'Screen watching and pictures', ('screen', 'watch', 'pictures', 'photos', 'screenshots', 'visual search'),
            'what just happened on your screen, and pictures found by what they look like', (
        Line('watch my screen', 'notes what changes on screen, kept on this PC for two hours', 'watch_screen'),
        Line('what was that error?', 'what happened on screen, from what it noted', 'screen_recap'),
        Line('stop watching my screen', 'turns it off and deletes what it noted', 'watch_screen'),
        Line('(the camera button, or a photo in a Discord DM) what plant is this?',
             'send JARVIS a photo and ask about it; the local vision model looks', 'look_at_photo'),
        Line('send me a screenshot', 'a picture of your screen, here or “…on Discord”', 'send_screenshot'),
        Line('show me your browser', "what JARVIS's own browser has open", 'show_browser_page'),
        Line('send me the photo of my dog on the beach', 'one of your pictures, found by what is in it', 'send_photo'),
        Line('index my pictures', 'the local vision model describes your pictures in the background', 'index_pictures'),
        Line('find the screenshot with the blue error box', 'finds pictures by what they look like', 'find_picture'),
        Line('make me a blue aurora for my phone', 'the image maker: 1-6 original abstract images, made on this PC',
             'make_images'),
        Line('show my images', 'what the image maker has made, on screen', 'my_images'),
        Line('turn on the virtual desk', 'the PC camera watches for a closed hand: then a circle menu of your choices opens '
             'round your hand, and moving onto one picks it; over a button, closing your hand clicks it. Click the sign '
             '(or "stop watching my hands") to stop',
             'desk_mode'),
        Line('use my hand as the mouse', 'your hand moves the PC’s real pointer in every app: hold up an open hand to '
             'start, close it to click; touching the real mouse takes it back. "Stop using my hand as the mouse" stops it',
             'desk_mode'),
        Line("what's on my desk menu?", 'the virtual desk\'s choices; "add play my study playlist to my desk menu", '
             '"take weather off my desk menu"', 'desk_menu'),
        Line('activate camera mode', 'the camera fills the screen and JARVIS looks too. Tap something and it asks '
             '"Is that a mug in the middle? If so, I can look it up." and listens: say yes, or what it really is. On '
             'a PC, gestures too: point at something and hold still (the same as a tap), thumbs up (looks it up), '
             'open hand (clears the outlines); "stop camera mode" ends it',
             'camera_mode'),
        Line('highlight it', 'in camera mode: outlines what you were just talking about on the feed (or "highlight '
             'the keyboard"); tap the feed to point at something yourself', 'camera_highlight'),
        Line('turn on room memory', 'while camera mode is on, JARVIS keeps a picture now and then, on this PC only, '
             'for a week; "forget my room" deletes them', 'room_memory'),
        Line('where are my keys?', 'where it last saw them: marked on the camera, or in the room picture they were '
             'in, with when and where (the picture only on the PC)', 'find_item'),
        Line('send those images to my phone', 'the newest ones, over Tailscale (asks first)', 'send_images_to_phone'),
    )),
    Section('knowledge', 'What JARVIS knows, joined up', ('knowledge', 'graph', 'people', 'connections', 'who'),
            'people, projects, events, files and memories, and how they connect', (
        Line('what do you know about Sam?', 'everything tied to a person, project or place', 'knowledge_about'),
        Line('Sam works on the board game app', 'notes how two things connect', 'link_things'),
        Line('how is Brightwater connected?', 'what a project links to', 'knowledge_about'),
    )),
    Section('browsing', 'Browsing', ('browser', 'browse', 'chrome', 'edge', 'extension', 'tab', 'tabs', 'website',
                                     'bookmark', 'bookmarks', 'history', 'download', 'downloads', 'form', 'forms',
                                     'phishing'),
            "JARVIS's own browser, and your Chrome and Edge through the JARVIS extension", (
        Line('open your browser', "opens JARVIS's own browser window, on a search page", 'browser_open'),
        Line('open bbc.co.uk in your browser', "opens it in JARVIS's own browser window (not your Chrome)", 'browser_open'),
        Line('search for flights to Denver in your browser', 'a web search there', 'browser_open'),
        Line('click Sign up on the page', 'clicks on the page (asks before submitting anything)', 'browser_click'),
        Line('type Denver in the search box on the page', 'fills a field (never passwords or card numbers)', 'browser_type'),
        Line('fill in the form on the page', 'your saved name, email, phone and address; never passwords, cards or ID numbers',
             'browser_fill_form'),
        Line('submit the form', 'sends what was filled, after asking you', 'browser_submit_form'),
        Line('summarise this tab', 'reads the tab you have open in Chrome or Edge', 'chrome_current_tab'),
        Line('what did I select?', 'the text you selected', 'chrome_selection'),
        Line('go to my YouTube tab', 'switches to a tab, in either browser', 'chrome_switch_tab'),
        Line('close my YouTube tabs', 'closes matching tabs (asks when it is more than 3)', 'chrome_close_tabs'),
        Line('bookmark this in Recipes', 'adds the page you are on to a bookmark folder', 'bookmark_page'),
        Line('find my bookmark about tax forms', 'searches your bookmarks', 'bookmarks'),
        Line('what was that site about standing desks I looked at yesterday?', 'searches your history, on this PC',
             'browser_history'),
        Line('what did I just download?', 'your latest downloads and where they came from', 'browser_downloads'),
        Line('open my last download', 'opens it (a program is only shown in its folder)', 'open_download'),
        Line('is paypa1.com legit?', 'checks an address for look-alikes of well-known sites', 'check_site'),
        Line('pair the browser extension', 'a code to connect the JARVIS extension in Chrome or Edge',
             'pair_chrome_extension'),
    )),
    Section('projects', 'Projects: apps, sites, games and code',
            ('project', 'projects', 'build', 'coding', 'claude code', 'code projects', 'deploy', 'publish',
             'snapshot', 'snapshots', 'exe', 'installable'),
            'big coding jobs handed to Claude Code, which builds, tests and reports back; snapshots to go back to, '
            'fixing what fails, phone and Windows apps, and publishing', (
        Line('build me a habit tracker app', 'Claude Code builds it in its own folder and reports back', 'start_project'),
        Line("while I'm away for two hours, build me a budgeting website",
             'keeps testing and improving until the time is used', 'start_project'),
        Line('work on my snake game for an hour', 'carries on with a project', 'start_project'),
        Line('the tests are failing in my snake game, fix them',
             'fixes and retests up to three times, keeps only a version that passes, then reports', 'fix_project'),
        Line('snapshot my tip calculator', 'a local backup of its files, taken before and after every job too',
             'snapshot_project'),
        Line('go back to before the last change', 'always asks first; what is there now is saved first',
             'restore_project'),
        Line("what's changed in my game since this morning?", 'file by file, from its snapshots', 'project_changes'),
        Line('make the tip calculator installable', 'a phone app that works offline, checked in a browser',
             'make_installable'),
        Line('make my snake game an exe', 'a Windows app, started once to check it runs', 'package_desktop_app'),
        Line('make my snake game an iPhone app',
             'an .ipa built on GitHub’s Macs, for Sideloadly or AltStore; asks first', 'build_iphone_app'),
        Line('put my tip calculator online', 'GitHub Pages; asks first, and refuses if it finds a secret',
             'deploy_site'),
        Line('stop the project', 'stops it', 'stop_task'),
    )),
    Section('reminders', 'Reminders and timers', ('reminder', 'reminders', 'remind', 'timer', 'timers', 'alarm'),
            'one-off and repeating reminders, timers', (
        Line('remind me at 7 to call Dad', 'a reminder, also as a Windows notification', 'schedule_notification'),
        Line('every weekday at 7:30 tell me to stretch', 'a repeating reminder', 'schedule_notification'),
        Line('set a timer for 10 minutes', 'a timer, shown by the core while it runs: tap it to pause or cancel', 'timer'),
        Line('pause the timer', 'or “resume the timer”', 'timer'),
        Line('start the timer again', 'the one that just finished, the same length; or press “again” on it', 'timer'),
        Line('remind me to drink water every hour', 'a loop: again and again, 8am to 10pm unless you say otherwise', 'start_loop'),
        Line('every 30 minutes, check my email and tell me if anything is urgent', 'a loop that does any job; it only speaks up when there’s something to say', 'start_loop'),
        Line('every morning at 8, summarise my unread emails', 'loops on any schedule', 'start_loop'),
        Line('check if my website is up every 2 hours until 5pm', 'loops that end by themselves (“until 5pm”, “for 3 hours”, “10 times”)', 'start_loop'),
        Line('pause the water loop', 'pause, resume (“resume the water loop”) or stop a loop', 'pause_loop'),
        Line('what loops do I have?', 'the list', 'list_loops'),
        Line('what reminders do I have?', 'the list', 'list_reminders'),
        Line("cancel the 7 o'clock reminder", 'cancels one', 'cancel_reminder'),
    )),
    Section('checklists', 'Checklists', ('checklist', 'checklists', 'lists', 'list', 'grocery', 'shopping', 'workout'),
            'grocery lists, workouts, anything to tick off', (
        Line('show me my checklists', 'opens them: pick one, tap to check and uncheck', 'show_checklists'),
        Line('make a grocery list: eggs, milk and bread', 'a new checklist', 'make_checklist'),
        Line('add butter to my grocery list', 'adds items', 'add_to_checklist'),
        Line('check off eggs', 'ticks one off (“uncheck eggs” to undo)', 'check_off'),
        Line("what's on my grocery list?", 'reads it out', 'show_checklists'),
        Line('reset my workout list', 'unticks everything to use it again', 'reset_checklist'),
        Line('clear the checked items from my grocery list', 'removes what you got', 'reset_checklist'),
        Line('delete my packing list', 'deletes a whole list (asks first)', 'delete_checklist'),
    )),
    Section('pages', 'Your pages', ('pages', 'page', 'my pages', 'tracker', 'trackers'),
            'small pages JARVIS designs for you: counters, numbers, checklists, logs and notes', (
        Line('make me a page to track my water and sleep', 'JARVIS designs it and it appears in Your pages', 'make_page'),
        Line('build me a reading tracker', 'the same, from a few words', 'make_page'),
        Line('list my pages', 'opens Your pages', 'my_pages'),
        Line("what's on my water page?", 'reads one out and opens it', 'my_pages'),
        Line('add 2 to water', 'adds to a counter or number on one of your pages', 'change_page'),
        Line('delete my water page', 'deletes a page and what was entered on it (asks first)', 'delete_page'),
    )),
    Section('widgets', 'Widgets on the main screen', ('widgets', 'widget', 'cards', 'home screen', 'main screen'),
            'optional cards round the core: clock, timers, weather, lists, counters, your own', (
        Line('add a weather widget', 'also clock, timers, countdowns, next event, due soon, now playing, note, checklist, counter and this PC', 'add_widget'),
        Line('put my timers on the screen', 'the same, in other words', 'add_widget'),
        Line('make me a widget that counts my pushups today', 'a new one, made for you; what you enter is kept in Your pages too', 'add_widget'),
        Line('add a days until Christmas widget', 'or any day, or one of your countdowns', 'add_widget'),
        Line('make the clock widget bigger', 'also smaller, wider, taller, or a new name', 'change_widget'),
        Line('move the weather widget to the top left', 'left, right, up, down or a corner', 'change_widget'),
        Line('remove the weather widget', 'hides it; “bring back my weather widget” has everything it had', 'remove_widget'),
        Line('edit my widgets', 'drag them, pull a corner to resize, × to remove; “done editing widgets” when finished', 'my_widgets'),
        Line('what widgets can I add?', 'lists them', 'my_widgets'),
        Line('save my widgets as school day', 'a whole set under a name; “use my school day widgets” switches to it', 'widget_preset'),
        Line('use my night widgets at night', 'a saved set that comes up by itself at that time of day', 'widget_preset'),
        Line('reset my widgets', 'takes them all off; “bring my widgets back” undoes it', 'remove_widget'),
    )),
    Section('models3d', '3D models', ('3d', '3d model', '3d models', 'stl', '3mf', 'obj', 'glb',
                                      '3d print', '3d printing', 'blender', 'low poly', 'toys', 'keychain', 'name plate', 'fidget', 'fidget board', 'fidget spinner', 'flexi', 'gyro', 'fit test', '3d printer',
                                      'phone stand', 'tablet stand', 'cable clip', 'nut and bolt', 'box', 'gift', 'filament'),
            'toys, words and other 3D models from a sentence, to spin and download for 3D printing or games', (
        Line('make me a toy dinosaur', 'JARVIS designs it and opens it to spin: any toy, animal, vehicle or figure', 'make_3d_model'),
        Line('make me a 3D model of a blue dragon with a crown', 'say what it wears, holds or has; then “make it red” or “give it a scarf”', 'make_3d_model'),
        Line('make me a keychain of a cat', 'any toy, small, with a ring to hang it by', 'make_3d_model'),
        Line('make me a fidget board with gears, sliders and a joystick', 'parts that really move once it’s 3D printed, in one go: also dials, buttons, bumps, a spiral', 'make_3d_model'),
        Line('make me a flexi dragon', 'an animal that wiggles once it’s printed (also a snake, shark, lizard, axolotl…)', 'make_3d_model'),
        Line('make me a fidget spinner with 4 arms', 'or “… for a bearing”, or “make me a gyro keychain”', 'make_3d_model'),
        Line('make me a fit test', 'print it first: it shows the gap your printer needs, so moving parts move', 'make_3d_model'),
        Line('make me a phone stand', 'or a tablet stand, a cable clip for 4 cables, a nut and bolt, a box with a sliding lid: measured to work, no supports', 'make_3d_model'),
        Line('my printer’s gap is 0.3', 'everything that moves is made with it from then on', 'set_printer_gap'),
        Line('my printer is a Bambu A1 mini', 'or “my print bed is 220 by 220”: every model then says whether it fits', 'set_printer'),
        Line('will the dragon fit my printer?', 'whether it fits, roughly how much filament, and how to print it', 'check_3d_print'),
        Line('split the dragon to fit my printer', 'too big for your printer: cut into pieces that each fit, to glue together', 'split_3d_model'),
        Line('make a birthday present for Sam', 'a keychain with their name (a tag for a pet), and when their birthday is', 'make_3d_gift'),
        Line('I printed the dragon, it came out a bit stuck', 'logs the print, and says what gap to try next', 'log_3d_print'),
        Line('what have I printed this month?', 'the prints you told it about', 'list_3d_prints'),
        Line('the print will be done in 3h40', 'a reminder when it\'s time to take it off the bed', 'schedule_notification'),
        Line('I have black, white and red PLA', 'the filament on your shelf', 'set_filaments'),
        Line('I\'m out of white PLA', 'noted, and put on your shopping list', 'filament_low'),
        Line('which filaments do I need for the dragon?', 'its colours, and which you don\'t have', 'filament_colours'),
        Line('make the dragon in my colours', 'or “only black and white”: the files use those colours too', 'only_my_colours'),
        Line('make me the word LUCKY in gold', 'real letters standing on a base (or cursive, block, rainbow…)', 'make_3d_word'),
        Line('make me a heart keychain that says MOM', 'a keychain with a hole for the ring; or “a name plate that says …”', 'make_3d_word'),
        Line('make my name in 3D', 'your name, to put on a desk', 'make_3d_word'),
        Line('make me a 3D model of a rocket', 'JARVIS designs it from shapes and opens it to spin', 'make_3d_model'),
        Line('make a low-poly treasure chest', 'the same, from a few words', 'make_3d_model'),
        Line('change the rocket model so the fins are red', 'changes it (the last versions are kept)', 'change_3d_model'),
        Line('change the LUCKY model to say HAPPY', 'or “… so it’s cursive”, “… so the base is black”', 'change_3d_model'),
        Line('undo the last change to the rocket model', 'back a version', 'undo_3d_model'),
        Line('make the rocket model twice as big', 'or “half the size”, “20% smaller”: scaled evenly',
             'resize_3d_model'),
        Line('make the rocket model 10 cm tall', 'an exact size for printing, scaled evenly (cm, mm or inches)',
             'resize_3d_model'),
        Line('make a copy of the rocket model', 'a separate copy to try changes on; the original stays', 'copy_3d_model'),
        Line('rename the rocket model to Saturn V', 'a new name', 'rename_3d_model'),
        Line('save the rocket model as an STL', 'files in Documents\\JARVIS 3D Models (STL, 3MF, OBJ, GLB)', 'save_3d_model'),
        Line('show my 3D models', 'opens 3D models, to spin and download them', 'my_3d_models'),
        Line('delete the rocket 3D model', 'deletes it and its earlier versions (asks first)', 'delete_3d_model'),
    )),
    Section('countdowns', 'Countdowns', ('countdown', 'countdowns', 'how long'),
            'countdowns on the main screen, how long until anything', (
        Line('countdown to the World Cup', 'a countdown on the main screen', 'add_countdown'),
        Line('countdown to Sam\'s birthday', 'uses the birthday you told JARVIS; birthdays and holidays move on to next year\'s by themselves, and your countdowns are in the morning brief', 'add_countdown'),
        Line('how long until Christmas?', 'days, hours and minutes to go', 'how_long_until'),
        Line('remove the World Cup countdown', 'takes one off', 'remove_countdown'),
    )),
    Section('calendar', 'Calendar and your day', ('calendar', 'day', 'schedule', 'meetings', 'plan'),
            'your calendar, free time, new events, a plan for the day', (
        Line("what's on this weekend?", 'your calendar for a day, a weekend or a week; also "what\u2019s my next meeting?"',
             'calendar_view'),
        Line('add the dentist on Friday at 3pm to my calendar', 'a new event (asks first); repeats too: "football every '
             'Tuesday at 7pm", "Mum\u2019s birthday on 12 June every year", "holiday from the 24th to the 28th"',
             'calendar_create'),
        Line("when's the dentist?", 'the next time an event is on', 'calendar_find'),
        Line('cancel football this week', 'that time only, or "for good"; "move the dentist to 4pm" (asks first)',
             'calendar_modify'),
        Line('am I free Thursday afternoon?', "yes, or what's on then", 'calendar_view'),
        Line('when am I free tomorrow afternoon?', 'free time', 'find_free_time'),
        Line('plan my evening', 'checks your calendar, the weather, reminders and to-dos, then sets the reminders that '
             'help (when to leave, a free slot for a to-do) and says what it set; also "plan my day", "plan tomorrow"',
             'plan_my_time'),
        Line('plan my week', 'a plan from your calendar, tasks and goals', 'plan_my_day'),
        Line('any calendar clashes this week?', 'events that overlap, or leave under 15 minutes to get between places',
             'calendar_clashes'),
        Line('stop announcing meetings', 'no spoken "Dentist starts in 15 minutes" (it still shows)', 'announcements'),
        Line('turn on proactive mode', 'JARVIS speaks up by itself when something needs you: work you asked for done, an OK '
             'it\u2019s waiting for, homework due tomorrow, the PC running out of space, something dangerous stopped; '
             '"stop telling me when my PC is full" turns one off', 'announcements'),
        Line('where did my time go this week?', 'time per app and per project, from activity on this PC',
             'where_my_time_went'),
        Line('what should I do next?', "a suggestion from what's due", 'what_should_i_do_next'),
    )),
    Section('email', 'Email', ('email', 'mail', 'inbox'),
            "what's new, search, read, and reply (only after you approve)", (
        Line('any new emails?', "what's new, without marking anything read", 'check_email'),
        Line('any important emails?', 'people you write back to, money, deadlines and deliveries; a new one is said '
             'out loud as it arrives', 'important_emails'),
        Line('stop announcing emails', 'JARVIS stops saying new important emails out loud (they still show); '
             '"don\u2019t say who emails are from" keeps it to "you\u2019ve got an important email"', 'announcements'),
        Line('summarise my inbox', 'by the local model on this PC; mail never leaves it', 'summarise_inbox'),
        Line('where are my packages?', 'from your shipping emails: status and expected day', 'packages'),
        Line("what's due this week?", 'school work, from the emails Google Classroom, Canvas and teachers send', 'due_soon'),
        Line('find the email from my landlord', 'searches your mailbox', 'search_email'),
        Line('read me the latest one', 'reads a message', 'read_email'),
        Line("reply and say I'll be there", 'sends only after you approve it', 'send_email'),
        Line('any replies waiting?', "JARVIS's own mailbox (optional): mail you forward to it gets a drafted reply", 'mail_replies_waiting'),
        Line('send the reply to Sam', 'sends it from JARVIS’s mailbox, always after you approve the exact text', 'send_mail_reply'),
        Line('make the reply to Sam shorter', 'rewrites a waiting reply', 'redraft_mail_reply'),
    )),
    Section('files', 'Files and documents', ('files', 'file', 'documents', 'folders', 'pdf', 'word', 'letter',
                                             'spreadsheet', 'excel'),
            'write Word documents, spreadsheets and PDFs; find, list, move and tidy files; questions about your '
            'documents; summaries', (
        Line('write me a letter to my landlord about the broken heating', 'a Word document in your documents folder, '
             'with anything it doesn’t know left in [brackets]', 'create_document'),
        Line('make a spreadsheet of my monthly bills', 'an Excel file, with totals that add up by themselves',
             'create_document'),
        Line('write a packing list for camping as a PDF', 'or a Word doc or text file', 'create_document'),
        Line('save that as a Word doc', 'keeps JARVIS’s last answer as a file', 'create_document'),
        Line('add sunscreen to the packing list doc', 'changes one it wrote, from what’s in the file now',
             'change_document'),
        Line('undo the last change to the landlord letter', 'back a version', 'undo_document_change'),
        Line('save the landlord letter as a PDF', 'a copy as another kind of file', 'convert_document'),
        Line('open the landlord letter', 'on the PC; the Download button gets it on your phone', 'open_document'),
        Line('what documents have you made?', 'the list, and opens Documents', 'my_documents'),
        Line('find my resume', 'finds files', 'find_files'),
        Line('what files did I change today?', 'newest first, with where they are', 'recently_changed_files'),
        Line('open the spreadsheet I edited earlier', 'the newest file you changed, or one you name; programs are only shown', 'open_recent_file'),
        Line("what's in my Downloads folder?", 'lists a folder', 'list_folder'),
        Line('what does my lease say about pets?', 'answers from your documents, citing them', 'search_documents'),
        Line('summarise this PDF', 'a summary of a document', 'summarise_document'),
        Line('move the invoices into a folder called Taxes', 'moves, copies and creates', 'move_file'),
        Line('delete the old installers', 'to a recoverable trash, after asking', 'delete_file'),
    )),
    Section('computer', 'Your computer', ('computer', 'pc', 'apps', 'system', 'volume', 'screen', 'terminal',
                                          'updates', 'bluetooth', 'printer', 'display', 'troubleshoot', 'startup',
                                          'spending', 'ai cost', 'ai costs', 'budget'),
            "apps, sound and devices, updates, terminal commands, fixing problems, system health, what's on screen", (
        Line('open Spotify', 'opens apps', 'launch_app'),
        Line('close Chrome', 'closes them', 'close_app'),
        Line('volume to 30%', 'volume', 'volume_control'),
        Line('pause the music', 'media keys', 'media_control'),
        Line("what's using my CPU?", 'CPU, memory, disk, GPU and network', 'system_status'),
        Line('why is my PC slow?', "what's heavy, frozen or crashing, from Windows' own logs; fixes only after you say yes", 'troubleshoot'),
        Line('Discord is frozen', 'checks it, then offers to close and reopen it (asks first)', 'troubleshoot'),
        Line('what starts with my PC?', 'startup apps; "stop Spotify starting with Windows" asks first', 'startup_apps'),
        Line('run ipconfig', 'a terminal command; ones that change something are texted to you on Discord to approve', 'run_command'),
        Line('any updates?', 'apps with updates waiting; the Sunday review lists them too', 'check_updates'),
        Line('update them', 'installs the updates (asks first; leaves Python, Ollama and Tailscale unless named)', 'install_updates'),
        Line('switch to my headphones', 'which speakers or headset sound plays through; "mute my mic"', 'sound_output'),
        Line('connect my Beats', 'Bluetooth headphones and speakers; "turn Bluetooth off"; what is connected', 'bluetooth'),
        Line('extend my screens', 'extend, duplicate or one screen; "night light on"', 'display_mode'),
        Line("what's in the print queue?", 'printers, printing a file, clearing a stuck queue', 'printers'),
        Line('tidy my downloads', 'asks first, then sorts files into folders by type; deletes nothing, and can be undone', 'tidy_downloads'),
        Line('tidy my downloads every week', 'sorts them every Sunday morning; “undo the Downloads clean-up” puts a run back', 'tidy_downloads'),
        Line('dark mode on', 'dark or light mode; "open Bluetooth settings" opens that Settings page', 'windows_settings'),
        Line('take a screenshot', 'captures the screen', 'take_screenshot'),
        Line('what am I looking at?', "reads what's on screen", 'look_at_screen'),
        Line('run diagnostics', "what's broken in JARVIS's setup and how to fix it; safe repairs done on the spot", 'run_diagnostics'),
        Line('what went wrong lately?', 'failed requests, tool errors, corrections and claims, with what would fix them', 'what_went_wrong'),
        Line('which models do you use?', 'the local models for chat, coding, pictures… and what is loaded', 'local_models'),
        Line('what model are you using?', 'which model talks to you and which writes code, and how fast each is here', 'current_model'),
        Line('switch to qwen 3.8', 'another installed model talks to you; "switch back to the default model" undoes it', 'switch_model'),
        Line('get the coding model', 'downloads the model made for code (asks first: it’s big); code goes to the everyday one until then', 'get_coding_model'),
        Line('start Ollama', 'starts the program the local models run in, when it’s closed', 'start_ollama'),
        Line('use devstral for coding', 'coding questions, the coding specialist and changes to JARVIS itself, all at once', 'switch_model'),
        Line('how fast is gemma4:26b?', 'asks it one short question and times it on this PC', 'try_model'),
        Line('use gemma3 for pictures', 'picks the local model for one kind of work', 'use_model'),
        Line('how much have I spent on AI this month?', 'every cloud AI priced, local models free; also System → AI spending', 'ai_spending'),
        Line('set my AI spending limit to $20', 'at the limit JARVIS uses only the local model until the 1st; '
             'raising or removing it asks first', 'set_ai_spending_limit'),
        Line('set up https for my phone', 'so voice mode can use the phone microphone', 'phone_https'),
    )),
    Section('command', 'Command Center', ('command center', 'command centre', 'dashboard', 'overview', 'models',
                                          'ai status', 'model manager'),
            'every part of JARVIS on one page, a live tile each; Ctrl+Shift+J opens it', (
        Line('open command center', 'agents, tasks, memory, security, automations, system, backups, devices and more', 'open_panel'),
        Line('open models', "what's loaded on the graphics card and which model does what, with a picker for each", 'open_panel'),
        Line('open the model switcher', 'every installed model: talk or code with it, or Try it to time it; MODEL under STANDING BY switches too', 'open_panel'),
        Line('which models do you use?', 'the same, said in the chat', 'local_models'),
    )),
    Section('sleep', 'Sleep mode and the night restart', ('sleep', 'sleep mode', 'restart', 'reboot', 'nightly',
                                                         'always on', 'monitor', 'screen off', 'display off'),
            "the screen off while the PC stays on, and a restart once a night that puts sleep mode back on", (
        Line('go to sleep', "the screen goes off and the PC stays on; any key or mouse move brings it back", 'sleep_mode'),
        Line('wake up, Jarvis', 'or “Jarvis, wake up”: wakes it, turns the screen back on and shows JARVIS on the PC', 'sleep_mode'),
        Line('turn on wake up Jarvis', "then saying it opens JARVIS in your browser even when it's closed; the PC listens for that by "
             'itself, nothing is recorded (also in Settings, under Voice)', 'wake_launch'),
        Line('restart my pc every night at 12 am', "once nobody's used it for 10 minutes, with 2 minutes' warning; "
             'if JARVIS was asleep, it goes back to sleep afterwards', 'night_restart'),
        Line('when does my pc restart?', "the time set, and why tonight's is waiting, if it is", 'night_restart'),
        Line('turn off the nightly restart', 'or change it on the System screen, under Night restart', 'night_restart'),
        Line('cancel shutdown', "stops a restart during its 2 minutes' warning", 'power_control'),
    )),
    Section('backups', 'Backups and problems', ('backup', 'backups', 'back up', 'reliability', 'crash', 'crashing',
                                                'problems', 'disk space', 'database', 'restore', 'undo'),
            "a checked copy of JARVIS's data every day on another drive, putting one back, and a message to you "
            "when something's wrong that restarting can't fix", (
        Line('when was the last backup?', 'when, where they are kept, whether each copy checked out, any problems', 'backups'),
        Line('back up JARVIS now', 'copies its data to the backup folder on the other drive and checks the copy', 'backup_jarvis'),
        Line("restore yesterday's backup", 'asks first; keeps a checked copy of now, then restarts to put it back',
             'restore_backup'),
        Line('undo the restore', 'puts back the copy made just before the last restore', 'restore_backup'),
        Line("put my settings files back from yesterday's backup", 'at the PC: .env, sealed keys and mail '
             'accounts, kept sealed with every backup; asks first', 'restore_settings_files'),
        Line('open System', 'backups, the daily database check, drive space and open problems, under Reliability', 'open_panel'),
    )),
    Section('away', "Work while you're away", ('away', 'unattended', 'build', 'tasks', 'background', 'overnight',
                                                'shut down', 'shutdown', 'cloud', 'night', 'leaving', 'leave',
                                                'going out', 'heading out'),
            "unattended building while you're out, background tasks, and project work that survives the PC "
            "shutting down", (
        Line("I'm leaving", "pauses what's playing and locks the PC, makes a backup, checks itself for bugs, "
             'refreshes research watches, builds the next thing on your leaving list, and sends alerts to your '
             'phone', 'im_leaving'),
        Line("I'm heading out for 2 hours, build me a budgeting app", 'the same, building that', 'im_leaving'),
        Line('next time I leave, build me a habit tracker', 'adds it to your leaving list', 'leaving_add'),
        Line("when I'm back, remind me to call the bank", "said first when you're back (in the welcome-back note too)",
             'leaving_remind'),
        Line("what's on my leaving list?", 'what it will do when you leave, and the list', 'leaving_list'),
        Line('take the habit tracker off my leaving list', 'or “clear my leaving list”', 'leaving_remove'),
        Line("don't lock the PC when I leave", 'each part can be switched off (While away panel)', 'leaving_setting'),
        Line("while I'm away for an hour, build me a habit tracker", 'builds, tests and reports honestly', 'start_away_work'),
        Line("never mind, I'm staying", "calls off “I'm leaving”: out of away mode, nothing undone",
             'leaving_call_off'),
        Line("I'm back", 'what happened while you were out, and what was built', 'welcome_back'),
        Line('stop the away work', 'stops it', 'stop_away_work'),
        Line("what's running?", 'background tasks', 'list_tasks'),
        Line('what happens when I shut down?', 'project jobs pause and pick up where they stopped, or carry on in '
             'the cloud if you set that up', 'overnight_work'),
        Line('keep working on it overnight', 'asks first, then the running project carries on in your private '
             'GitHub repository while the PC is off', 'send_project_overnight'),
        Line('bring my work home', 'looks at the cloud runs now; finished work comes back (snapshot first)',
             'overnight_work'),
    )),
    Section('agents', 'Agents that work together', ('agents', 'agent', 'team', 'teams', 'specialists', 'multi-agent'),
            'six agents (developer, research, computer, memory, manager and Core) that split a job and report back', (
        Line('get my agents to find what is slowing my PC and look up fixes',
             'Core splits the job, the right agents work side by side, and the report comes back here', 'team_task'),
        Line('ask the research agent to compare the Pixel 9 and the iPhone 16',
             'one job for one agent: developer, research, computer, memory or manager', 'run_agent'),
        Line('what are the agents doing?', "who's working on what, and how each has been doing", 'agent_status'),
        Line('stop the agents', 'stops them all ("stop the research agent" stops one)', 'stop_agent'),
        Line('what can the research agent do?',
             'what each may do; "don’t let the computer agent delete files" takes it away, giving more only at the PC',
             'agent_permissions'),
    )),
    Section('automations', 'Automations and schedules',
            ('automation', 'automations', 'schedules', 'routines', 'workflows', 'workflow'),
            'step-by-step workflows with ifs and approvals, scheduled jobs, rules, modes', (
        Line('when I open Spotify, set the volume to 30%', 'an automation from a sentence (shown to you before it saves)', 'build_automation'),
        Line('whenever I start playing a game, switch to gaming mode', 'triggers: apps, games, idle, internet, files, CPU', 'build_automation'),
        Line('every morning at 8, tell me the weather', 'a scheduled job', 'create_schedule'),
        Line('every Sunday at 6pm, ask me first, then check for software updates',
             'an approval step: asks on Discord and on screen, a no stops it', 'build_automation'),
        Line('what plugins do I have?', 'plugins: new skills from the plugins folder, each off until you look at it; '
             '"add the dice example plugin", "make a plugin called weather station"', 'list_plugins'),
        Line('turn on the dice plugin', "shows what it is and what it says it uses, then asks; then its own words work "
             '("roll 2d6"). "Turn off the dice plugin"', 'plugin_on'),
        Line('when I say set up for homework, open Google Classroom, start study mode for 45 minutes and play my study playlist',
             'a routine: one thing said does each step in order (shown to you before it saves)', 'make_chain'),
        Line('set up for homework', 'runs that routine; the work card shows each step, and the chat gets what each '
             'one did; "stop the routine" stops it', 'run_chain'),
        Line('what routines do I have?', 'their words and steps; "delete the movie night routine"', 'list_chains'),
        Line('what automations do I have?', 'the list', 'list_automations'),
        Line("why didn't my game mode automation work?", 'what each step did last time, and why', 'automation_history'),
        Line('test my welcome back automation', 'a dry run: which way each If goes, nothing is done', 'control_automation'),
        Line('stop that automation', 'stops one that is running', 'control_automation'),
        Line('open Automations', 'the step builder, templates, import and export, live runs', 'open_panel'),
        Line('study mode for 45 minutes', 'a timer, a quiet screen, and notifications wait until it ends; “done studying” ends it early',
             'study_mode'),
        Line('my study playlist is Lo-fi Beats', 'study mode starts it on Spotify', 'study_playlist'),
        Line("I'm showing someone", 'show mode: your email, notes, memory, chats and private widgets are off the screen until “I’m done '
             'showing”', 'show_mode'),
        Line('switch to focus mode', 'modes that quiet notifications', 'set_mode'),
    )),
    Section('memory', 'Memory', ('memory', 'remember', 'forget', 'timeline', 'history'),
            'facts about you, seen and deletable; old ones kept in history; your timeline', (
        Line("remember I'm vegetarian", 'keeps a lasting fact', 'remember'),
        Line("remember I'm in Paris this week", 'only until it ends, then it moves to history', 'remember'),
        Line('what do you remember about me?', 'what it knows', 'recall'),
        Line('put it back', 'undoes the last memory it updated; the newer one goes to history', 'restore_memory'),
        Line('where did I used to live?', 'what it used to know, and why it stopped', 'memory_history'),
        Line('those are right', 'answers the evening “are these right?” question (or “2 is wrong”)', 'confirm_memories'),
        Line('what happened in March?', 'your timeline: life events, finished goals and projects, past calendar, journal', 'timeline'),
        Line('add to my timeline that I graduated in June', 'puts an event on it', 'add_to_timeline'),
        Line('what did we talk about yesterday?', 'what was talked about and done that day ("on Monday", "last week")', 'earlier_days'),
        Line('when did we last talk about the printer?', 'the days it came up, and what was said first', 'when_we_talked'),
        Line('what was I working on yesterday?', 'the documents, projects and work pages you spent time on, numbered '
             '("open the second one" next)', 'worked_on'),
        Line('pick up where I left off', 'opens the last thing you worked on; "pull up the essay I worked on Tuesday", '
             '"open everything I worked on yesterday"; then "summarize it", "send it to my phone", "remind me to finish '
             'it tomorrow"', 'open_worked_on'),
        Line('forget what we talked about yesterday', "forgets JARVIS's write-up of that day; the chats stay in History", 'forget_days'),
        Line("forget that I'm vegetarian", 'deletes it', 'forget'),
        Line('what are you going to ask me about?', 'things you mentioned (a quiz, an interview) that it will ask how '
             'they went, once, afterwards; "don\u2019t ask about the quiz", "stop following up"', 'follow_ups'),
    )),
    Section('you', 'You: getting to know you', ('you', 'about me', 'get to know me', 'know me', 'interests', 'birthdays',
                                                'start my day', 'my teams', 'scores', 'sports', 'learned', 'learning', 'profile',
                                                'digital twin', 'twin', 'predictions', 'my routine'),
            'what you tell JARVIS about yourself and what it does with it, and what it has noticed; change or delete any of it', (
        Line('get to know me', 'a few questions, one at a time: skip any, stop any time, carry on later', 'get_to_know_me'),
        Line('what do you know about me?', 'what you’ve told it, and what it has noticed', 'about_me'),
        Line('start my day', 'opens what you open first on the PC, and gives you your brief', 'start_my_day'),
        Line('when I first get on my PC, open Discord and Spotify', 'does it by itself, the first time you’re there each day', 'tell_about_me'),
        Line("what's new for me?", 'fresh headlines on the things you’re into', 'new_for_me'),
        Line("what's the news?", 'the top headlines with their sources; “news about …” for one topic', 'news_now'),
        Line('how are my teams doing?', 'last result, the score if they’re playing, and the next game', 'team_scores'),
        Line('follow the Yankees', 'results and today’s games in your morning brief (or “unfollow …”)', 'follow_team'),
        Line('only tell me final scores', 'how much you hear about your teams: every score, the end, or nothing', 'score_alerts'),
        Line('what have you learned about me?', 'the apps you use and when, what you ask, your projects', 'about_me'),
        Line('forget that I open Steam in the evening', 'deletes it, and it won’t be learned again', 'change_about_me'),
        Line('stop learning from my email', 'switches that kind off and forgets what it learned', 'change_about_me'),
        Line('open You', 'everything learned, the questions it asked once, and the rules you said yes to (with undo)', 'open_panel'),
    )),
    Section('goals', 'Goals', ('goals', 'goal', 'habits', 'long term', 'medium term', 'progress'),
            "medium- and long-term goals, and whether you're on track", (
        Line('my goal is to save $5,000 by December', 'a goal with a number, tracked as you go', 'set_life_goal'),
        Line('long-term goal: learn Spanish by next summer', 'a goal tracked by milestones (suggested, yours to change)', 'set_life_goal'),
        Line('I saved $300 toward my savings goal', 'progress: numbers add up, words tick milestones', 'goal_checkin'),
        Line('how are my goals going?', 'each goal against the time gone: ahead, on track or behind, and the pace needed', 'life_goals'),
        Line('add a milestone to my Spanish goal: pass the A2 test', 'more steps on the way', 'goal_milestone'),
        Line('pause my Spanish goal', 'pause, resume, drop, or “I reached my savings goal”', 'life_goal_status'),
        Line('what are my habits?', 'your routines', 'my_habits'),
    )),
    Section('workout', 'Workouts', ('workout', 'workouts', 'gym', 'lifting', 'exercise', 'training', 'spotify',
                                    'music', 'song', 'shuffle'),
            'a workout by voice: a call, your playlist, sets logged, and progress over time', (
        Line("it's time to work out", 'calls you on Discord, starts your playlist on your phone, says the first exercise',
             'start_workout'),
        Line('did 10 at 50', 'logs a set of the exercise in hand, ticks it off, compares with last time', 'log_set'),
        Line('chest press 3 sets of 10 at 50 pounds', 'names the exercise too', 'log_set'),
        Line("what's next?", 'the next exercise on your Workout list, last time\'s numbers and what to aim for',
             'next_exercise'),
        Line('rest 90 seconds', '"rest\'s up" on the call when it\'s time', 'rest_timer'),
        Line('skip leg curl', 'moves on without ticking it', 'skip_exercise'),
        Line("how's my chest press going?", 'your best set each workout, and the trend', 'exercise_progress'),
        Line('done working out', 'a summary of the workout', 'end_workout'),
        Line('how did my last workout go?', 'what you did last time', 'workout_history'),
        Line('reset my workout list every Monday, Wednesday and Friday', 'unticks it by itself on your gym days',
             'auto_reset_checklist'),
        Line('split my workout into leg day, arm day, chest and back', 'a list per day, by muscle group; “and add some more” adds new exercises', 'split_workout'),
        Line("it's leg day", 'starts that day; “it is time to work out” picks the next day in turn', 'start_workout'),
        Line('connect Spotify', 'set up once, so workouts start your playlist', 'connect_spotify'),
        Line('my workout playlist is Gym Hype', 'the playlist workouts start', 'set_workout_playlist'),
        Line('skip this song on Spotify', 'the phone\'s Spotify, during a workout', 'spotify_control'),
        Line('play Yellow by Coldplay', 'or “play some Daft Punk”, “play the album Discovery”: on the device Spotify is using', 'spotify_play_music'),
        Line("what's playing?", 'the song, artist and album on Spotify, and where', 'spotify_now_playing'),
        Line('turn the music up', 'or “set the Spotify volume to 40”, “shuffle on”', 'spotify_volume'),
        Line('play Yellow next', 'or “queue up Mr. Brightside”: after the song that\'s on', 'spotify_queue'),
        Line('like this song', 'or “save this song”: what\'s playing goes in your Liked Songs (if Spotify was '
             'connected before 2.1.1, say “connect Spotify” once more first)', 'spotify_like'),
        Line('remove this song from my likes', 'or “unlike this”: takes what\'s playing out of your Liked Songs',
             'spotify_like'),
    )),
    Section('listening', 'Voice and listening', ('listening', 'wake word', 'microphone', 'mic', 'talk mode',
                                                 'speak over', 'barge in', 'pause listening'),
            'pause the wake word, waiting during calls and games, speaking over JARVIS, the words it knows', (
        Line('stop listening for an hour', 'the wake word pauses and the microphone is let go', 'wake_word_pause'),
        Line('start listening again', 'ends the pause', 'wake_word_pause'),
        Line('are you listening?', 'says whether it is, and why not (a call, a game, a pause)', 'wake_word_pause'),
        Line('turn off hearing me quietly', 'your name said softly or from across the room is checked by its words '
             '(on by default)', 'change_setting'),
        Line('is JARVIS online?', 'who can reach JARVIS: this PC, your Tailscale devices, and the public link for AI '
             'apps (off unless you turn it on)', 'online_status'),
        Line('put JARVIS online', 'a public link (Tailscale Funnel) to the connector door only, never the rest of '
             'JARVIS; asks first. "Take JARVIS offline" closes it', 'online_link_on'),
        Line('order coffee pods from the practice shop', 'orders from a shop you trust: on its own inside your limits '
             '(Settings, Ordering), after an undo window; otherwise it asks', 'shop_order'),
        Line('cancel that order', 'stops an order still in its undo window: nothing reaches the shop', 'shop_cancel'),
        Line('which AI apps are connected?', 'AI apps like Claude can use JARVIS as a connector once you say yes on '
             'your screen (Settings, AI apps); "disconnect the AI apps" cuts them off', 'ai_apps_status'),
        Line('be my coach', 'a personality style: JARVIS (the usual), friend, coach or straight to the point; '
             '"what personality styles do you have?"', 'personality_style'),
        Line('be more playful', '"fewer jokes", "be more casual", "talk less": a step at a time; "undo that" puts it '
             'back', 'personality_adjust'),
        Line('turn off pausing the wake word in calls', 'it waits during calls unless you say so', 'change_setting'),
        Line('turn off speaking over you', 'in talk mode, talking over a reply stops it (on by default)',
             'change_setting'),
        Line('turn off listening for my answer', 'when a spoken reply ends with a question, the microphone opens '
             'for the answer by itself, with no wake word (on by default)', 'change_setting'),
        Line('would a bigger model hear me better?', 'measures small.en against the speech model in use (asks '
             'before downloading it); never switches by itself', 'compare_speech_models'),
    )),
    Section('settings', 'Settings, just by saying it', ('settings', 'setting', 'theme', 'voice', 'colours', 'colors'),
            'wake word, answer length, voice, themes, skill colours, undo', (
        Line('turn on the wake word', 'say “Jarvis, …” to start', 'change_setting'),
        Line('make your answers shorter', 'answer length', 'change_setting'),
        Line('speak a bit slower', 'voice speed and volume', 'change_setting'),
        Line('switch to the Ember theme', 'themes', 'change_setting'),
        Line('stop changing colours', 'skill colours on or off', 'change_setting'),
        Line('Christmas mode', 'a Santa hat, lights and falling snow, then “Want some Christmas music?” (Spotify, else '
             'iHeart); add “with iHeart” or “with no music”; “turn off Christmas mode” ends it', 'christmas_mode'),
        Line('show me the Santa tracker', 'Google’s Santa Tracker as a widget, 1 December to 6 January; Christmas mode '
             'puts it up too', 'add_widget'),
        Line('where’s Santa?', 'asks Google’s Santa Tracker and says where he is, where he’s flying next and how many '
             'presents he’s delivered; before Christmas Eve, when he takes off', 'santa_where'),
        Line('activate Ultron mode', 'asks first, then the screen goes red and JARVIS gets raw, blunt and over the '
             'top -- same safety; "back to JARVIS" ends it', 'ultron_mode'),
        Line('clear the view', 'the results board and job cards off the screen; also “tidy the board” and “bring the '
             'results back”', 'screen_view'),
        Line('set the mood to evening', 'how I sound and move by the time of day: morning, day, evening, night, auto '
             'or off; “what mood are you in?”', 'jarvis_mood'),
        Line('use 24-hour time', 'or “use 12-hour time”: how times are said in replies, reminders and the brief '
             '(Windows\' setting until you say)', 'change_setting'),
        Line('turn off notification learning', 'notifications you always dismiss unread stop coming in quieter '
             '(it never touches critical ones, reminders, timers, security or calendar)', 'change_setting'),
        Line('undo that', 'takes back the last thing I did, whatever it was (or says why it can\'t)', 'undo_that'),
    )),
    Section('screens', 'Screens', ('screens', 'panels', 'open', 'menu'),
            'open or close any part of JARVIS by name', (
        Line('open reminders', 'opens any part of JARVIS by name', 'open_panel'),
        Line('close that', 'closes it', 'open_panel'),
    )),
    Section('discord', 'Discord', ('discord', 'bot'),
            'chat with JARVIS through your own Discord bot, notifications as DMs, calls in voice', (
        Line('pair Discord', 'chat with JARVIS from your own Discord bot', 'discord_pair'),
        Line('send my notifications to Discord', 'reminders and finished research as DMs', 'discord_notify'),
        Line('answer me in Discord servers too', '@mentions in servers, not only DMs', 'discord_servers'),
        Line('turn off Discord', 'stops the bot', 'discord_switch'),
        Line('unpair Discord', 'nobody can use it until you pair again', 'discord_unpair'),
        Line('call me on Discord', 'DMs you to join voice, then talks to you there', 'discord_call'),
        Line('send me the tip calculator on Discord', "a project's files and screenshots, to your DMs", 'discord_send_project'),
        Line('hang up', 'ends the call', 'discord_hang_up'),
        Line('call me for reminders', 'reminders ring as a Discord call', 'discord_call_reminders'),
        Line('how will you reach me?', 'a text when something big happens, a call only when it can’t wait, no calls at night',
             'reach_out'),
        Line('stop calling me', 'texts only from now on (say “you can call me again” to undo)', 'reach_out'),
        Line('continue this on my phone', 'calls you on Discord and carries on this same conversation', 'continue_on_phone'),
        Line('continue on my computer', 'hands the call back to the JARVIS screen on your PC', 'continue_on_computer'),
    ), needs="discord_pair"),
    Section('devices', 'Phone and devices',
            ('phone', 'devices', 'device', 'smart home', 'home', 'permissions', 'iphone app', 'tablet'),
            'what each device may do, send files to your phone, smart home', (
        Line('what can my phone do?', "each device's switches, and which device you're asking from", 'devices'),
        Line('stop my phone from deleting files', 'tighten a device from anywhere; allowing more only at the PC',
             'device_permission'),
        Line('let my phone delete files for an hour', 'a change for a while: it goes back by itself, and you are told',
             'device_permission'),
        Line('disconnect my tablet', 'it has to pair again to get back in', 'disconnect_device'),
        Line('open Devices', 'pair a phone, rename, and every switch', 'open_panel'),
        Line('send this file to my phone', 'to your devices', 'send_file_to_device'),
        Line('turn off the living room lights', 'smart home, through Home Assistant', 'smart_home_control'),
        Line('connect my smart plugs', 'Smart Life / Tuya plugs (Aoycocr and others): the steps, in Integrations; then “turn off the desk lamp” by the name in the app, “…in 30 minutes” or “…every night at 11”, “…when I leave”, “save this as movie time”, “how much power is the heater using”', 'smart_plug'),
    )),
    Section('selfedit', 'Editing JARVIS itself', ('self-edit', 'selfedit', 'self edit', 'code', 'edit yourself'),
            "a separate local model edits JARVIS's own code, checked and undoable", (
        Line('edit yourself so the clock shows seconds', 'a separate local model writes the change; nothing is written yet', 'edit_yourself'),
        Line('apply it', 'writes it, checks it, puts it back if it breaks', 'apply_edit'),
        Line('undo that edit', 'restores the file', 'undo_edit'),
        Line('which model edits your code?', 'the code model', 'self_edit_model'),
    ), needs="self_edit_model"),
    Section('self', 'JARVIS itself', ('itself', 'jarvis itself', 'yourself', 'version', 'update', 'updates', 'release',
                                      'publish', 'self-aware', 'self aware', 'your github', 'problem report',
                                      'bug report', 'report'),
            'what JARVIS knows about itself, checking itself, and publishing its own updates', (
        Line('tell me about yourself', 'its version, its code, how long it has been up, errors in its log', 'about_yourself'),
        Line('show me how you work', 'a simple diagram to show other people: what happens when you ask for something, what stays on '
             'this PC, and a request to follow all the way through; it can be saved as a picture', 'show_how_it_works'),
        Line('what version are you?', 'its version and where its code lives', 'about_yourself'),
        Line("what's new?", 'a short tour of what this version added, one thing at a time', 'whats_new'),
        Line('is everything set up?', 'a checklist: what works, what is switched off or not connected, with a button to fix it where '
             'JARVIS can', 'check_setup'),
        Line("what's new since your last release?", "what's waiting to be published", 'about_yourself'),
        Line("why didn't you do that?", 'the rule that held a command back, or what went wrong; “do it anyway” runs it', 'why_not'),
        Line('check your phrases', 'do the everyday phrases still reach the right command (JARVIS checks each night too)', 'check_phrases'),
        Line('check yourself for bugs', 'runs its whole test suite and reads its own log; the result comes back here',
             'check_yourself'),
        Line('how many people have downloaded you?', 'stars, downloads and open issues on its GitHub', 'your_github'),
        Line('is there a new version of JARVIS?', 'checks its GitHub releases; a copy installed from the download is '
             'also told once, by itself, when one is out', 'check_jarvis_update'),
        Line('update JARVIS', 'asks first, then downloads the new version, checks it and restarts to put it in place; '
             'your chats, memories, notes, settings and keys stay as they are', 'update_jarvis'),
        Line('stop telling me about new versions', 'or “tell me when a new version is out”', 'jarvis_update_alerts'),
        Line('make a problem report', 'a text file on your desktop to send to whoever helps you with JARVIS: no chats, '
             "no keys, personal details taken out; it isn't sent anywhere", 'problem_report'),
        Line('publish an update', 'gets one ready (version, notes, a check for anything private, the tests), then '
             'asks you before it goes to GitHub', 'publish_update'),
        Line("how's the update going?", 'where it stands', 'update_status'),
        Line('open JARVIS itself', 'the panel: about it, its GitHub, and the update with its notes', 'open_panel'),
    )),
    Section('security', 'Security Guardian', ('security', 'guardian', 'lockdown', 'lock down', 'safety'),
            'watches every action JARVIS takes; lock it down any time', (
        Line('lock down', 'freezes JARVIS at once: only reading and stopping things work', 'security_lockdown'),
        Line('unlock', 'ends a lockdown; only at the PC itself', 'security_unlock'),
        Line('security status', 'what the Guardian blocked or asked about, and why', 'security_status'),
        Line('turn off the guardian ai', 'rules only; asks first', 'guardian_ai'),
        Line('open Security', 'the Security Center: what was blocked, Lock down, and Revoke for each device', 'open_panel'),
    )),
    Section('privacy', 'Security check-up and your data', ('check-up', 'checkup', 'security check', 'privacy',
                                                           'permissions', 'permission report', 'retention', 'tidy',
                                                           'data', 'keys', 'secrets', 'how long', 'virus',
                                                           'malware', 'download safe', 'suspicious', 'block site',
                                                           'blocked sites', 'unblock', 'recovery code', 'recovery',
                                                           'windows reset', 'reset'),
            'how safe JARVIS is set up, who may do what, and how long it keeps things', (
        Line('run a security check', 'encryption, sealed keys, who can get in, devices, backups, antivirus and more',
             'security_checkup'),
        Line('make a recovery code', 'shown once on the Security screen, at the PC, and never kept: if Windows is '
             'ever reset, it opens your conversations, memories and notes again', 'recovery_code'),
        Line('use my recovery code', 'after a Windows reset: enter it under Security → Recovery code to unlock '
             'your data', 'recovery_code'),
        Line('permission report', 'what each device and agent may do, what is connected, and every change',
             'permission_report'),
        Line('save the permission report', 'a copy in Documents\\JARVIS Reports', 'permission_report'),
        Line('what data do you keep', 'each kind of record, how many, and for how long', 'data_kept'),
        Line('keep the activity log for 30 days', 'a limit for one kind; the audit log keeps 90 days at least',
             'set_data_limit'),
        Line('turn on tidying', 'old records removed daily after the backup; shows what goes and asks first',
             'data_tidying'),
        Line('remove the keys from my chats', 'keys and tokens pasted into past chats, replaced with a note',
             'clear_chat_secrets'),
        Line('seal the keys in .env', 'at the PC: plain-text keys moved into encrypted storage', 'seal_env_secrets'),
        Line('sign out everywhere', 'every browser signed in with the password; paired phones are separate',
             'sign_out_everywhere'),
        Line('is my last download safe', 'Defender scan, a program dressed as a document, a fake source site, '
             'signature and macros; nothing is opened', 'check_file'),
        Line('check setup.exe', 'the same for one file, in Downloads or on the Desktop', 'check_file'),
        Line('what downloads did you check', 'new downloads that could run something are checked as they land',
             'checked_downloads'),
        Line('stop checking my downloads', 'asks first; “check my downloads again” turns it back on',
             'download_checks'),
        Line('block example.com', 'JARVIS never contacts it: not read, not opened, not handed to any tool',
             'block_site'),
        Line('which sites have I blocked', 'the list; “unblock example.com” asks first', 'blocked_sites'),
    )),
    Section('remote', 'Remote control of your PC', ('remote', 'remote control', 'control my pc', 'mouse', 'desktop'),
            'JARVIS on your real mouse and keyboard, for jobs you ask for; Ctrl+Alt+End stops it', (
        Line('turn on remote control', 'once, at the PC; stopping always works', 'remote_enable'),
        Line('on my PC, open Notepad and write a shopping list', 'looks, does a step, checks, across apps', 'do_on_pc'),
        Line("what's on my screen right now?", 'a screenshot, also to your phone or Discord', 'pc_screenshot'),
        Line('stop', 'lets go at once (so does Ctrl+Alt+End; moving the mouse pauses it)', 'remote_stop'),
        Line('resume', 'carries on after a pause', 'remote_resume'),
        Line('maximise Chrome', 'switch, move, minimise or close windows', 'pc_window'),
        Line('authorize my phone', 'at the PC: a code the phone enters once', 'authorize_device'),
        Line('disconnect all devices', 'every phone and Discord account, at once, from anywhere', 'remote_disconnect'),
    )),
    Section('developer', 'Developer tools', ('developer', 'dev', 'git', 'tests', 'programming'),
            'error explanations, tests, git, code review', (
        Line('explain this error: …', 'against the real source', 'explain_error'),
        Line('run the tests', 'runs them', 'run_tests'),
        Line('what changed in git?', 'status, diffs and history', 'git_status'),
        Line('review my changes', 'a code review', 'review_code'),
    )),
)

_ASKED = re.compile(r"(?:/help|/commands|help|commands|what\s+can\s+you\s+do|what\s+do\s+you\s+do|"
                    r"what\s+(?:can|should)\s+i\s+(?:say|ask(?:\s+you)?)|what\s+(?:things|words)\s+can\s+i\s+say|"
                    r"list\s+(?:(?:your|all(?:\s+your)?)\s+)?commands|show\s+me\s+(?:the\s+|your\s+)?commands)"
                    r"(?:\s+(?:with|for|on|about))?(?:\s+(?P<topic>.+))?", re.I)


def help_said(message: str) -> Optional[str]:
    """The topic asked about ('' for everything) if this asks for help, else None."""
    said = " ".join((message or "").strip().strip("?!.").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    m = _ASKED.fullmatch(said)
    if not m:
        return None
    topic = (m.group("topic") or "").strip().lower()
    # "help me write an email" is a request, not a question about JARVIS:
    # without the slash, only an area's own name counts as a topic.
    if topic and not said.startswith("/") and not _exact(topic):
        return None
    return topic


def _exact(topic: str) -> bool:
    return topic in ("skills", "skill") or any(
        topic in (s.key, s.title.lower()) or topic in s.aliases for s in SECTIONS)


def _section(topic: str) -> Optional[Section]:
    topic = topic.lower().strip()
    for section in SECTIONS:
        if topic in (section.key, section.title.lower()) or topic in section.aliases:
            return section
    for section in SECTIONS:                  # "help with my email" -> email
        if any(re.search(rf"\b{re.escape(alias)}\b", topic) for alias in (section.key,) + section.aliases):
            return section
    return None


def _available(registry, permissions, section: Section) -> List[Tuple[Line, str]]:
    """The section's lines whose tools exist, with a note when one is switched off."""
    from ..core.permissions import REGISTRY

    labels = {p.key: p.label for p in REGISTRY}
    if section.needs and (registry is None or registry.get(section.needs) is None):
        return []
    out = []
    for line in section.lines:
        tool = registry.get(line.tool) if registry is not None else None
        if tool is None:
            continue
        note = ""
        key = getattr(tool, "permission", "") or ""
        if key and permissions is not None and not permissions.allowed(key):
            note = f"off: turn on “{labels.get(key, key)}” in Permissions"
        out.append((line, note))
    return out


def _skills(skills) -> List[Any]:
    if skills is None:
        return []
    try:
        return sorted((s for s in skills.all() if s.enabled), key=lambda s: s.name)
    except Exception:
        return []


def build_help(registry, skills=None, permissions=None, topic: str = "") -> str:
    """The help text: the overview, or every line of one area."""
    topic = (topic or "").strip().lower()
    if topic in ("skills", "skill", "slash", "slash commands"):
        enabled = _skills(skills)
        if not enabled:
            return "No skills are installed. Open Skills to write or import one."
        rows = [f"- `/{s.name}` — {s.description}" for s in enabled]
        return "**Skills** — type the name with a slash, then what you want:\n" + "\n".join(rows)

    if topic:
        section = _section(topic)
        if section is None:
            names = ", ".join(s.key for s in SECTIONS) + ", skills"
            return f"There's no help for “{topic}”. Try /help with one of: {names}."
        lines = _available(registry, permissions, section)
        if not lines:
            return f"This copy of JARVIS doesn't have {section.title.lower()}."
        rows = [f"- “{line.say}” — {line.what}" + (f" ({note})" if note else "") for line, note in lines]
        return f"**{section.title}**\n" + "\n".join(rows)

    out = ["## What JARVIS can do",
           "Say it or type it. Plain requests happen at once; anything risky asks you first. "
           "`/help <area>` lists everything in one area, e.g. `/help email`.", ""]
    for section in SECTIONS:
        lines = _available(registry, permissions, section)
        if not lines:
            continue
        tries = " · ".join(f"“{line.say}”" for line, _ in lines[:2])
        off = " Some of it is switched off in Permissions." if any(note for _, note in lines) else ""
        # One list item per area: a renderer joins plain line breaks into one paragraph.
        out.append(f"- **{section.title}** (`/help {section.key}`): {section.summary}.{off} "
                   f"Try {tries}")
    enabled = _skills(skills)
    if enabled:
        names = " ".join(f"`/{s.name}`" for s in enabled)
        out.append(f"- **Skills** (`/help skills`): {names}")
    return "\n".join(out)
