"""Build a separate Violet Detector v1.00a executable with a teleport binding."""

import argparse
import hashlib
from pathlib import Path
import struct
import tempfile


SOURCE_SHA256 = "ff4f5e0d0a2dcbb071b3a1f0652e8b864146ba155466ba0c57445013edd951af"
IMAGE_BASE = 0x400000
TEXT_ADDRESS = 0x401000
TEXT_OFFSET = 0x400
MOD_SECTION = 0x512000
MOD_SIGNATURE = b"TH165-TELEPORT\0"
OUTPUT_NAME = "th165_easy_teleport.exe"
SAVE_MODES = ("separate", "shared")

# Bits unused by the original game that fit in each replay frame's input word.
TELEPORT = 0x1000
MOD_INPUT = 0x2000
PREVIEW_INPUT = 0x4000
PREVIEW_CANCEL = 0x8000
INPUT = 0x4B1308
PREVIOUS_INPUT = 0x4B130C
INPUT_REPETITIONS = 0x4B1320
WINDOW_ACTIVE = 0x507B80
DIRECTION = 0xF0
TARGET_TIMER = 0x16680
PAD_BINDING = 0x4B132C  # unused fifth slot in the original config's pad array
PAD_DRAFT = 0x5AF8  # fifth slot in the key config's temporary pad array
PAD_AUXILIARY = 0x4B1336
PAD_AUXILIARY_DRAFT = 0x5AFA  # stock swapping already checks the sixth temporary slot
PAD_ROW = 6
PAD_DRAFT_INDEX = 4

# Virtual-key codes are the ASCII values. DirectInput uses scan codes instead.
KEYS = {
    "A": 0x1E, "B": 0x30, "C": 0x2E, "E": 0x12, "F": 0x21, "G": 0x22,
    "H": 0x23, "I": 0x17, "J": 0x24, "K": 0x25, "L": 0x26, "M": 0x32,
    "N": 0x31, "O": 0x18, "T": 0x14, "U": 0x16, "V": 0x2F, "W": 0x11,
    "Y": 0x15,
}


class Code:
    def __init__(self):
        self.data = bytearray(MOD_SIGNATURE)
        self.labels = {}
        self.branches = []

    def label(self, name):
        self.labels[name] = MOD_SECTION + len(self.data)

    def emit(self, hex_bytes):
        self.data.extend(bytes.fromhex(hex_bytes))

    def dword(self, value):
        self.data.extend(struct.pack("<I", value))

    def branch(self, opcode, destination):
        self.emit(opcode)
        self.branches.append((len(self.data), destination))
        self.dword(0)

    def jump(self, destination):
        self.branch("e9", destination)

    def call(self, destination):
        self.branch("e8", destination)

    def finish(self):
        for offset, destination in self.branches:
            if isinstance(destination, str):
                destination = self.labels[destination]
            struct.pack_into("<i", self.data, offset, destination - (MOD_SECTION + offset + 4))
        return self.data


def install_hook(image, code, address, original, label, *, call=False):
    expected = bytes.fromhex(original)
    offset = address - TEXT_ADDRESS + TEXT_OFFSET
    if image[offset:offset + len(expected)] != expected:
        raise ValueError(f"Unexpected instructions at {address:08X}.")
    opcode = b"\xe8" if call else b"\xe9"
    branch = opcode + struct.pack("<i", code.labels[label] - (address + 5))
    image[offset:offset + len(expected)] = branch.ljust(len(expected), b"\x90")


def bind_keyboard(image, code, key):
    # The game stores the 256-byte keyboard state at [ebp-0x104]. Add the new
    # bit only after the original code has assembled the rest of the key mask.
    code.label("check_win32_keyboard")
    code.emit("85 c0")  # test eax, eax (GetKeyboardState succeeded)
    code.branch("0f 84", 0x401D69)
    code.emit("0f b6 b5 75 ff ff ff")  # replay the displaced movzx esi
    code.jump(0x401A06)
    install_hook(image, code, 0x4019FF, "0f b6 b5 75 ff ff ff", "check_win32_keyboard")

    for mode, scan_code in (("win32", ord(key)), ("directinput", KEYS[key])):
        code.label(f"{mode}_keyboard")
        if mode == "directinput":
            code.emit("25 a0 00 00 00")  # displaced and eax, 0xA0 for numpad 3
        code.emit("f6 85")  # test byte ptr [ebp + displacement], 0x80
        code.dword((scan_code - 0x104) & 0xFFFFFFFF)
        code.emit("80")
        code.branch("0f 84", 0x401D67)
        code.emit("81 ce")  # or esi, TELEPORT
        code.dword(TELEPORT)
        code.jump(0x401D67)

    install_hook(image, code, 0x401B9E, "e9 c4 01 00 00", "win32_keyboard")
    install_hook(image, code, 0x401D62, "25 a0 00 00 00", "directinput_keyboard")


def bind_gamepad(image, code, button):
    code.label("read_pad_binding")
    code.emit("0f bf 05")  # movsx eax, word ptr [PAD_BINDING]
    code.dword(PAD_BINDING)
    if button:
        code.emit("83 f8 ff")  # -1: config has no stored preference; -2: explicitly cleared
        code.branch("0f 85", "read_pad_done")
        code.emit("b8")
        code.dword(button - 1)
        code.label("read_pad_done")
    code.emit("c3")

    # JOYINFOEX.dwButtons is a 32-bit mask. EBX holds the accumulated input.
    code.label("winmm_gamepad")
    code.call("read_pad_binding")
    code.emit("83 f8 1f")  # cmp eax, 31 (also reject negative indices)
    code.branch("0f 87", "winmm_gamepad_done")
    code.emit("0f a3 44 24 34")  # bt dword ptr [esp+0x34], eax
    code.branch("0f 83", "winmm_gamepad_done")
    code.emit("81 cb")  # or ebx, TELEPORT
    code.dword(TELEPORT)
    code.label("winmm_gamepad_done")
    code.emit("8b 0d c0 9c 50 00")  # displaced mov ecx, [0x509CC0]
    code.jump(0x401792)
    install_hook(image, code, 0x40178C, "8b 0d c0 9c 50 00", "winmm_gamepad")

    # The original DirectInput routine merges keyboard input via its argument.
    code.label("directinput_gamepad")
    code.call("read_pad_binding")
    code.emit("83 f8 1f")
    code.branch("0f 87", "directinput_gamepad_done")
    code.emit("f6 44 04 78 80")  # test byte ptr [esp+eax+0x78], 0x80
    code.branch("0f 84", "directinput_gamepad_done")
    code.emit("81 4d 08")  # or dword ptr [ebp+8], TELEPORT
    code.dword(TELEPORT)
    code.label("directinput_gamepad_done")
    code.emit("0f b7 05 24 13 4b 00")  # displaced movzx eax, word ptr [0x4B1324]
    code.jump(0x4018B3)
    install_hook(image, code, 0x4018AC, "0f b7 05 24 13 4b 00", "directinput_gamepad")


def add_pad_config(image, code):
    # The stock menu has four bindings followed by Default and Quit. Give its
    # cursor one extra position and keep its existing exit and save behavior.
    image[0x45493D - TEXT_ADDRESS + TEXT_OFFSET] = PAD_ROW + 1
    image[0x454BFC - TEXT_ADDRESS + TEXT_OFFSET] = 32  # include the 32nd pad button

    code.label("restore_pad_draft")
    code.call("read_pad_binding")
    code.emit("83 f8 1f")
    code.branch("0f 86", "store_pad_draft")
    code.emit("b8 ff ff ff ff")  # use the stock unassigned value in the temporary array
    code.label("store_pad_draft")
    code.emit("66 89 86")  # mov word ptr [esi+PAD_DRAFT], ax
    code.dword(PAD_DRAFT)
    code.emit("66 a1")  # give the auxiliary binding a place in the stock swap logic
    code.dword(PAD_AUXILIARY)
    code.emit("66 89 86")
    code.dword(PAD_AUXILIARY_DRAFT)
    code.jump(0x454EF0)
    for address, original in (
        (0x454A16, "e8 d5 04 00 00"), (0x454D63, "e8 88 01 00 00"),
        (0x454E93, "e8 58 00 00 00"),
    ):
        install_hook(image, code, address, original, "restore_pad_draft", call=True)

    code.label("menu_cursor")
    code.emit("0f b7 07")  # movzx eax, word ptr [edi]
    code.emit(f"83 f8 {PAD_ROW:02x}")
    code.branch("0f 84", "menu_pad_cursor")
    code.emit(f"83 7f 04 {PAD_ROW:02x}")  # previous selection
    code.branch("0f 85", "menu_stock_cursor")
    code.call("stock_cursor_sprite")
    code.branch("0f 84", "menu_stock_cursor")
    code.emit("c7 80 e0 05 00 00 00 00 00 00")  # restore the sprite's x offset
    code.label("menu_stock_cursor")
    code.emit("0f b7 07")
    code.emit("66 83 c0 07 98")  # original animation selector
    code.jump(0x454B1A)
    code.label("menu_pad_cursor")
    code.call("stock_cursor_sprite")
    code.branch("0f 84", 0x454B3A)
    code.emit("c7 80 e0 05 00 00 00 00 80 c4")  # park the stock cursor offscreen
    code.jump(0x454B3A)
    code.label("stock_cursor_sprite")
    code.emit("8b 0d 8c d8 4e 00 ff b6 0c 04 00 00")  # look up the auxiliary ANM handle
    code.call(0x4752F0)
    code.emit("85 c0 c3")
    install_hook(image, code, 0x454B12, "0f b7 07 66 83 c0 07 98", "menu_cursor")

    code.label("check_pad_state")
    code.emit("85 c0")  # test eax, eax (HRESULT from GetDeviceState)
    code.branch("0f 88", 0x454BEB)  # keep the empty input buffer on failure
    code.emit("b9 20 00 00 00")  # displaced mov ecx, 32
    code.jump(0x454C17)
    install_hook(image, code, 0x454C12, "b9 20 00 00 00", "check_pad_state")

    code.label("assign_pad_button")
    code.emit("8b 17")  # EDX=cursor, ECX=zero-based pressed pad button
    code.emit("83 fa 03")
    code.branch("0f 8e", 0x454C37)  # keep the stock swapping on existing rows
    code.emit(f"83 fa {PAD_ROW:02x}")
    code.branch("0f 85", 0x454D18)
    code.emit("66 39 8e")  # Holding the already-selected pad button must not clear its binding.
    code.dword(PAD_DRAFT)
    code.branch("0f 84", 0x454EBA)
    code.emit(f"ba {PAD_DRAFT_INDEX:02x} 00 00 00")  # map the Teleport row to its temporary slot
    code.jump(0x454C37)  # swap with an existing action exactly like the other rows
    install_hook(image, code, 0x454C2C, "8b 17 83 fa 03 0f 8f e1 00 00 00", "assign_pad_button")

    code.label("finish_pad_swap")
    code.emit("66 89 8c 56 f0 5a 00 00")  # displaced store to the selected temporary slot
    code.emit(f"83 fa {PAD_DRAFT_INDEX:02x}")
    code.branch("0f 85", 0x454D09)
    code.emit("8b ce")  # mov ecx, esi
    code.call(0x454EF0)  # refresh the other rows to show the swap
    code.jump("confirm_pad_edit")  # skip processing the same press as X/Escape
    install_hook(image, code, 0x454D01, "66 89 8c 56 f0 5a 00 00", "finish_pad_swap")

    code.label("clear_pad_button")
    code.emit("a1 fc 0f 4b 00")  # original read of newly pressed inputs
    code.emit(f"83 3f {PAD_ROW:02x}")
    code.branch("0f 85", 0x454D1D)
    code.emit("a9 02 01 00 00")  # X or Escape with no pad button held
    code.branch("0f 84", 0x454EBA)
    code.emit("66 c7 86")  # mov word ptr [esi+PAD_DRAFT], -1
    code.dword(PAD_DRAFT)
    code.emit("ff ff")
    code.label("confirm_pad_edit")
    code.emit("51 6a 07")
    code.call(0x463E00)  # the game's confirm sound
    code.jump(0x454EBA)
    install_hook(image, code, 0x454D18, "a1 fc 0f 4b 00", "clear_pad_button")

    code.label("save_pad_binding")
    code.emit("0f b7 86")  # movzx eax, word ptr [esi+PAD_DRAFT]
    code.dword(PAD_DRAFT)
    code.emit("83 f8 1f")
    code.branch("0f 86", "store_pad_binding")
    code.emit("b8 fe ff ff ff")  # explicitly off, even if there was a build-time default
    code.label("store_pad_binding")
    code.emit("66 a3")  # mov word ptr [PAD_BINDING], ax
    code.dword(PAD_BINDING)
    code.emit("66 8b 86")
    code.dword(PAD_AUXILIARY_DRAFT)
    code.emit("66 a3")
    code.dword(PAD_AUXILIARY)
    code.emit("0f 10 05 24 13 4b 00")  # stock pad array copy into th165.cfg's buffer
    code.jump(0x454DC4)
    install_hook(image, code, 0x454DBD, "0f 10 05 24 13 4b 00", "save_pad_binding")


def draw_pad_config(image, code):
    for name, value in (
        ("pad_row_position", struct.pack("<fff", 100, 448, 0)),
        ("pad_plain", b"  Teleport      %02d\0"),
        ("pad_inactive", b"  Teleport      --\0"),
        ("pad_selected", b"> Teleport      %02d  X: clear\0"),
        ("pad_selected_off", b"> Teleport      --  Press pad\0"),
    ):
        code.label(name)
        code.data.extend(value)

    code.label("draw_key_config")
    code.emit("83 79 18 04")  # only draw in Key Config
    code.branch("0f 85", "draw_stock_title")
    code.emit("83 79 20 02")  # only when it accepts input
    code.branch("0f 85", "draw_pad_done")
    code.emit("53 56 83 ec 04")  # preserve EBX/ESI and allocate the renderer's output slot
    code.emit("8b 1d f8 54 4b 00")  # EBX = the game's ASCII renderer
    code.emit("8b b3 0c c9 01 00")  # keep the previous renderer color
    code.emit("ff b3 14 c9 01 00 ff b3 18 c9 01 00")  # keep the previous text scale
    code.emit("c7 83 14 c9 01 00 00 00 c0 3f c7 83 18 c9 01 00 00 00 c0 3f")  # 1.5x
    code.emit("0f b7 91")  # movzx edx, word ptr [ecx+PAD_DRAFT]
    code.dword(PAD_DRAFT)
    code.emit(f"83 79 24 {PAD_ROW:02x}")
    code.branch("0f 84", "draw_pad_selected")
    code.emit("b8")
    code.dword(code.labels["pad_plain"])
    code.emit("83 fa 1f")
    code.branch("0f 86", "draw_pad_label")
    code.emit("b8")
    code.dword(code.labels["pad_inactive"])
    code.jump("draw_pad_label")

    code.label("draw_pad_selected")
    code.emit("c7 83 0c c9 01 00 75 da ff ff")  # gold while selected
    code.emit("b8")
    code.dword(code.labels["pad_selected"])
    code.emit("83 fa 1f")
    code.branch("0f 86", "draw_pad_label")
    code.emit("b8")
    code.dword(code.labels["pad_selected_off"])

    code.label("draw_pad_label")
    code.emit("8d 4c 24 08 52 50 68")  # output slot, then value, format, and position arguments
    code.dword(code.labels["pad_row_position"])
    code.emit("51 53")  # output slot and renderer arguments
    code.call(0x408180)
    code.emit("83 c4 14 8f 83 18 c9 01 00 8f 83 14 c9 01 00")  # restore text scale
    code.emit("83 c4 04 89 b3 0c c9 01 00 5e 5b")  # release output slot and restore color
    code.label("draw_pad_done")
    code.emit("b8 01 00 00 00 c3")  # the original draw callback returns 1

    code.label("draw_stock_title")
    code.emit("8b 41 18 83 e8 07")  # displaced instructions
    code.jump(0x452E86)
    install_hook(image, code, 0x452E80, "8b 41 18 83 e8 07", "draw_key_config")


def bind_teleport(image, code):
    # Inactive frames, including the first frame after refocusing, cancel an
    # unfinished preview. Store that decision in the replay's input word.
    code.label("window_activation")
    code.emit("89 35")  # displaced mov [WINDOW_ACTIVE], esi
    code.dword(WINDOW_ACTIVE)
    code.emit("85 f6")
    code.branch("0f 85", 0x460992)
    code.emit("80 0d")  # use bit 31 of the otherwise per-frame input repeat mask
    code.dword(INPUT_REPETITIONS + 3)
    code.emit("80")
    code.jump(0x460992)
    install_hook(image, code, 0x46098C, "89 35 80 7b 50 00", "window_activation")

    # Differentiate original, instant-teleport, and preview-teleport replays.
    code.label("record_input")
    code.emit("0f b7 05 f0 0f 4b 00")  # movzx eax, word ptr [0x4B0FF0]
    code.emit("0d")  # or eax, MOD_INPUT | PREVIEW_INPUT
    code.dword(MOD_INPUT | PREVIEW_INPUT)
    code.emit("f6 05")
    code.dword(INPUT_REPETITIONS + 3)
    code.emit("80")
    code.branch("0f 85", "record_preview_cancel")
    code.emit("83 3d")  # cmp dword ptr [WINDOW_ACTIVE], 0
    code.dword(WINDOW_ACTIVE)
    code.emit("00")
    code.branch("0f 85", 0x4502FB)
    code.label("record_preview_cancel")
    code.emit("0d")
    code.dword(PREVIEW_CANCEL)
    code.jump(0x4502FB)
    install_hook(image, code, 0x4502F4, "0f b7 05 f0 0f 4b 00", "record_input")

    # ECX holds current input and EDX holds player flags. This point is after
    # the original ESP level check and after any teleport already in progress.
    code.label("teleport_input")
    code.branch("0f 84", "start_or_move")  # ZF from the game's test edx, 0x200
    code.emit(f"f6 c5 {MOD_INPUT >> 8:02x}")  # test ch, MOD_INPUT >> 8
    code.branch("0f 84", 0x444885)  # original targeting for old replays
    code.jump("aim")

    code.label("start_or_move")
    code.emit(f"f6 c5 {MOD_INPUT >> 8:02x}")
    code.branch("0f 84", 0x44469D)  # original double-tap for old replays
    code.emit(f"f6 c5 {PREVIEW_CANCEL >> 8:02x}")
    code.branch("0f 85", 0x4446CB)
    code.emit(f"f6 c5 {TELEPORT >> 8:02x}")
    code.branch("0f 84", 0x4446CB)  # ordinary movement
    code.emit("f6 05")  # test the teleport bit in the previous input byte
    code.dword(PREVIOUS_INPUT + 1)
    code.emit(f"{TELEPORT >> 8:02x}")
    code.branch("0f 85", 0x4446CB)  # one teleport per press
    code.jump(0x444707)  # original entry to create the direction indicators
    install_hook(image, code, 0x444697, "0f 85 e8 01 00 00", "teleport_input")

    # Check directions in the same frame the indicators are created so the
    # chord also works when a direction is already held or pressed together.
    code.label("after_indicators")
    code.emit("8b 0d")  # mov ecx, [INPUT]
    code.dword(INPUT)
    code.emit(f"f6 c5 {MOD_INPUT >> 8:02x}")
    code.branch("0f 84", 0x4446CB)
    code.emit(f"f6 c5 {PREVIEW_INPUT >> 8:02x}")
    code.branch("0f 84", "aim_instant")
    code.emit("c7 87")  # the positive portion of the stock timer holds the last aim mask
    code.dword(TARGET_TIMER)
    code.dword(0)

    code.label("aim")
    code.emit(f"f6 c5 {PREVIEW_INPUT >> 8:02x}")
    code.branch("0f 85", "aim_preview")
    code.label("aim_instant")
    code.emit(f"f6 c5 {TELEPORT >> 8:02x}")
    code.branch("0f 84", "cancel")
    code.emit(f"f6 c1 {DIRECTION:02x}")  # test cl, DIRECTION
    code.branch("0f 84", 0x44532D)  # wait for direction while held
    code.emit("8b d1")  # EDX=input
    code.label("resolve_aim")
    code.emit("8b f2 83 e6 10")  # ESI=input & up bit
    code.jump(0x4448DC)  # stock direction, boundaries, motion, and cooldown

    code.label("aim_preview")
    code.emit(f"f6 c5 {PREVIEW_CANCEL >> 8:02x}")
    code.branch("0f 85", "cancel")
    code.emit("8b 97")  # mov edx, [edi+TARGET_TIMER] (last selected direction)
    code.dword(TARGET_TIMER)
    code.emit(f"f6 c5 {TELEPORT >> 8:02x}")
    code.branch("0f 84", "release_preview")
    code.emit(f"0f b6 c1 25 {DIRECTION:02x} 00 00 00")  # EAX = current direction bits
    code.branch("0f 84", "keep_preview_direction")
    code.emit("89 87")  # update the aim while the button is held
    code.dword(TARGET_TIMER)
    code.emit("85 d2")
    code.branch("0f 85", "keep_preview_direction")

    # Fade out the stock direction arrows on the first selection. The stock
    # center indicator becomes the marker for the selected destination.
    code.emit("33 f6")
    code.label("hide_aim_arrows")
    code.emit("6a 01 ff b4 37 40 67 01 00")  # interrupt 1 on the arrow at [edi+esi+0x16740]
    code.call(0x475400)
    code.emit("83 c6 04 83 fe 20")
    code.branch("0f 8c", "hide_aim_arrows")

    code.label("keep_preview_direction")
    code.emit("8b 97")
    code.dword(TARGET_TIMER)
    code.emit("85 d2")
    code.branch("0f 85", "resolve_aim")
    code.jump(0x44532D)

    code.label("release_preview")
    code.emit("85 d2")
    code.branch("0f 85", "resolve_aim")
    code.label("cancel")
    code.emit("c7 87")  # mov dword ptr [edi+TARGET_TIMER], 0
    code.dword(TARGET_TIMER)
    code.dword(0)
    code.jump(0x444C20)  # original targeting cleanup
    install_hook(image, code, 0x444880, "e9 40 fe ff ff", "after_indicators")
    add_preview_effect(image, code)


def add_preview_effect(image, code):
    # Use the same destination calculation for preview and travel. Avoid
    # incrementing the stock jump counter until the button is released.
    code.label("check_preview_counter")
    code.emit("8b 35")  # mov esi, [INPUT]
    code.dword(INPUT)
    code.emit("81 e6")
    code.dword(PREVIEW_INPUT | TELEPORT)
    code.emit("81 fe")
    code.dword(PREVIEW_INPUT | TELEPORT)
    code.branch("0f 84", 0x444995)
    code.emit("a1 2c 55 4b 00")  # displaced read of the game state
    code.jump(0x444972)
    install_hook(image, code, 0x44496D, "a1 2c 55 4b 00", "check_preview_counter")

    code.label("position_preview_marker")
    code.emit("a1")  # mov eax, [INPUT]
    code.dword(INPUT)
    code.emit("25")
    code.dword(PREVIEW_INPUT | TELEPORT)
    code.emit("3d")
    code.dword(PREVIEW_INPUT | TELEPORT)
    code.branch("0f 85", "stock_teleport_motion")
    code.emit("f3 0f 11 54 24 14 f3 0f 11 4c 24 18")  # save clipped X and Y across the lookup
    code.emit("8b 0d 8c d8 4e 00 ff b7 60 67 01 00")  # look up the stock center marker
    code.call(0x4752F0)
    code.emit("85 c0")
    code.branch("0f 84", 0x44532D)
    code.emit("f3 0f 7e 44 24 14 66 0f d6 80 e0 05 00 00")  # move the marker to the destination
    code.jump(0x44532D)  # exit this frame without moving the player

    code.label("stock_teleport_motion")
    code.emit("f3 0f 5c 97 0c 06 00 00")  # displaced subss xmm2, [edi+PLAYER_X]
    code.jump(0x444BB0)
    install_hook(image, code, 0x444BA8, "f3 0f 5c 97 0c 06 00 00", "position_preview_marker")


def isolate_save_directory(image, code):
    # Keep the stock %APPDATA%/ShanghaiAlice parent and change only its game
    # directory. Verify that the new directory can be opened before saves are
    # read or written, because stock th165 ignores a failed directory change.
    suffix = b"\\easy_teleport\0"
    code.label("isolated_directory_suffix")
    code.data.extend(suffix)
    code.label("isolated_directory_error")
    code.data.extend("easy_teleport の専用セーブフォルダーを開けません。".encode("cp932") + b"\0")
    code.label("isolated_directory_title")
    code.data.extend(b"easy_teleport\0")

    code.label("check_save_root")
    code.emit("85 c0")  # EAX is the length returned by GetEnvironmentVariableA
    code.branch("0f 84", "save_directory_failed")
    code.emit("3d")
    code.dword(0x1000 - len(b"\\ShanghaiAlice") - len(suffix) - 1)
    code.branch("0f 87", "save_directory_failed")
    code.jump(0x45FA76)  # create the original ShanghaiAlice parent
    install_hook(image, code, 0x45FA69, "80 3d 9d 7b 50 00 00 0f 84 a1 00 00 00", "check_save_root")

    code.label("create_isolated_directory")
    code.emit("56 57 8b f9 be")  # preserve registers, EDI=end of parent path
    code.dword(code.labels["isolated_directory_suffix"])
    code.emit("b9")
    code.dword(len(suffix))
    code.emit("fc f3 a4 5f 5e")  # copy the suffix including NUL
    code.emit("68 9d 7b 50 00")  # the game's APPDATA path buffer
    code.call(0x47FAB3)  # stock _mkdir, also safe when the directory already exists
    code.emit("83 c4 04")

    code.emit("68 9d 8b 50 00 68 00 10 00 00 ff 15 1c 61 49 00")  # GetCurrentDirectoryA
    code.emit("85 c0")
    code.branch("0f 84", "save_directory_failed")
    code.emit("3d 00 10 00 00")
    code.branch("0f 83", "save_directory_failed")
    for path in (0x507B9D, 0x508B9D):  # enter the save path, then return to the actual game directory
        code.emit("68")
        code.dword(path)
        code.emit("ff 15 20 61 49 00 85 c0")  # SetCurrentDirectoryA
        code.branch("0f 84", "save_directory_failed")
    code.jump(0x45FAF1)  # stock trailing slash and startup sequence
    install_hook(image, code, 0x45FACB,
                 "a1 b4 de 49 00 89 01 66 a1 b8 de 49 00 66 89 41 04 a0 ba de 49 00 "
                 "68 9d 7b 50 00 88 41 06 e8 c5 ff 01 00 83 c4 04", "create_isolated_directory")

    code.label("save_directory_failed")
    code.emit("6a 10 68")  # MB_ICONERROR, caption, text, no owner
    code.dword(code.labels["isolated_directory_title"])
    code.emit("68")
    code.dword(code.labels["isolated_directory_error"])
    code.emit("6a 00 ff 15 04 62 49 00")  # MessageBoxA
    code.emit("6a 01 ff 15 18 61 49 00 cc")  # ExitProcess(1)


def add_section(image, code):
    payload = code.finish()
    pe = struct.unpack_from("<I", image, 0x3C)[0]
    section_count = struct.unpack_from("<H", image, pe + 6)[0]
    optional = pe + 24
    optional_size = struct.unpack_from("<H", image, pe + 20)[0]
    section_alignment, file_alignment = struct.unpack_from("<II", image, optional + 32)
    old_image_size, header_size = struct.unpack_from("<II", image, optional + 56)
    code_size = struct.unpack_from("<I", image, optional + 4)[0]
    section_header = optional + optional_size + 40 * section_count
    if section_header + 40 > header_size or any(image[section_header:section_header + 40]):
        raise ValueError("No room for a new PE section header.")
    if old_image_size != MOD_SECTION - IMAGE_BASE or len(image) % file_alignment:
        raise ValueError("Unexpected PE section layout.")

    raw_size = (len(payload) + file_alignment - 1) // file_alignment * file_alignment
    virtual_size = (len(payload) + section_alignment - 1) // section_alignment * section_alignment
    struct.pack_into("<H", image, pe + 6, section_count + 1)
    struct.pack_into("<I", image, optional + 4, code_size + raw_size)
    struct.pack_into("<I", image, optional + 56, old_image_size + virtual_size)
    struct.pack_into("<I", image, optional + 64, 0)  # PE checksum is optional for this EXE
    struct.pack_into(
        "<8sIIIIIIHHI", image, section_header, b".tpmod", len(payload), old_image_size,
        raw_size, len(image), 0, 0, 0, 0, 0x60000020,  # read/execute code, never writable
    )
    image.extend(payload.ljust(raw_size, b"\0"))
    return image


def build(original, key, button, save_mode="separate"):
    if save_mode not in SAVE_MODES:
        raise ValueError(f"Unknown save mode: {save_mode}")
    if hashlib.sha256(original).hexdigest() != SOURCE_SHA256:
        raise ValueError("This build requires the matching original th165.exe (v1.00a).")
    image = bytearray(original)
    code = Code()
    if key != "NONE":
        bind_keyboard(image, code, key)
    bind_gamepad(image, code, button)
    bind_teleport(image, code)
    add_pad_config(image, code)
    draw_pad_config(image, code)
    if save_mode == "separate":
        isolate_save_directory(image, code)
    return add_section(image, code)


def write_executable(destination, data, original_size):
    if destination.exists():
        with destination.open("rb") as existing:
            existing.seek(original_size)
            if existing.read(len(MOD_SIGNATURE)) != MOD_SIGNATURE:
                raise ValueError(f"Existing {destination.name} was not generated by this script.")
    temporary = tempfile.NamedTemporaryFile(dir=destination.parent, delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(data)
        temporary_path.replace(destination)
    finally:
        temporary_path.unlink(missing_ok=True)


def gamepad_button(value):
    button = int(value)
    if not 0 <= button <= 32:
        raise argparse.ArgumentTypeError("use 1 through 32, or 0 to disable gamepad binding")
    return button


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key", type=str.upper, choices=(*KEYS, "NONE"), default="C",
                        help="keyboard binding (default: C)")
    parser.add_argument("--gamepad-button", type=gamepad_button, default=0, metavar="0-32",
                        help="initial pad binding until Key Config saves a choice (default: unassigned)")
    parser.add_argument("--save-mode", choices=SAVE_MODES, default="separate",
                        help="save profile (default: separate)")
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    output = root / OUTPUT_NAME
    try:
        original = (root / "th165.exe").read_bytes()
        patched = build(original, args.key, args.gamepad_button, args.save_mode)
        write_executable(output, patched, len(original))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(f"Created {output.name} (keyboard: {args.key}, pad default: {args.gamepad_button or 'unassigned'}, "
          f"saves: {args.save_mode}).")


if __name__ == "__main__":
    main()
