"""The words under the player's cards: made hand first, then any draw."""

import pytest

from poker.strength import hand_label

CASES = [
    (["Ah", "Ad"], [], "Pocket Aces"),
    (["7c", "7d"], [], "Pocket 7s"),
    (["Kh", "Ts"], [], "King high"),
    (["9h", "8h"], [], "9 high · suited"),
    (["Qh", "9c"], ["Qd", "4s", "2c"], "Pair of Queens"),
    (["Ah", "Kc"], ["6d", "6s", "2c"], "Pair of 6s on the board"),
    (["Qh", "9c"], ["Qd", "9s", "2c"], "Two pair, Queens and 9s"),
    (["7h", "7c"], ["7d", "Ks", "2c"], "Three 7s"),
    (["Ah", "Kh"], ["Qh", "7h", "2c"], "Ace high · flush draw"),
    (["9h", "8c"], ["7d", "6s", "2c"], "9 high · straight draw"),
    (["9h", "5c"], ["7d", "6s", "2c"], "9 high · inside straight draw"),
    (["Jh", "Th"], ["9h", "8c", "2h"], "Jack high · flush draw · straight draw"),
    (["Ah", "2c"], ["3d", "4s", "Kc"], "Ace high · inside straight draw"),   # the wheel: A-2-3-4 needs a 5
    (["9h", "8c"], ["7d", "6s", "5c"], "Straight"),
    (["Ah", "3h"], ["Kh", "7h", "2h"], "Flush"),
    (["Kh", "Kc"], ["Kd", "7s", "7c"], "Full house"),
    (["2h", "3c"], ["Td", "Js", "Qc"], "Queen high"),                        # the straight draw is all on the board
    (["Qh", "9c"], ["Qd", "4s", "2c", "8d", "Th"], "Pair of Queens"),        # river: no draws
]


@pytest.mark.parametrize("hole,board,label", CASES)
def test_the_label_names_the_hand_and_its_draws(hole, board, label):
    assert hand_label(hole, board) == label
