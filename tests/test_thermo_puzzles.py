import unittest

from sudoku.puzzle import SudokuPuzzle

def create_puzzle():
    grid = [
        [0, 0, 4, 6, 7, 8, 9, 1, 2],
        [6, 7, 2, 1, 9, 5, 3, 4, 8],
        [1, 9, 8, 3, 4, 2, 5, 6, 7],
        [8, 5, 9, 7, 6, 1, 4, 2, 3],
        [4, 2, 6, 8, 5, 3, 7, 9, 1],
        [7, 1, 3, 9, 2, 4, 8, 5, 6],
        [9, 6, 1, 5, 3, 7, 2, 8, 4],
        [2, 8, 7, 4, 1, 9, 6, 3, 5],
        [3, 4, 5, 2, 8, 6, 1, 7, 9],
    ]

    puzzle = SudokuPuzzle(grid)

    puzzle.add_thermometer([
        (0, 1),
        (0, 2),
        (0, 3),
        (0, 4),
        (0, 5),
        (0, 6),
    ])

    return puzzle

class TestThermoPuzzle(unittest.TestCase):

    def test_unique_solution(self):
        puzzle = create_puzzle()

        status, solutions, solver = puzzle.check_uniqueness()

        self.assertEqual(status, "unique")
        self.assertEqual(len(solutions), 1)

        solution = solutions[0]

        # Check every constraint.
        for constraint in puzzle.constraints:
            self.assertTrue(
                constraint.is_satisfied(solution)
            )


if __name__ == "__main__":
    unittest.main()