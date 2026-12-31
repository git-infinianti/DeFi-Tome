class_name MapSpots
extends RefCounted
## Where everything stands on the map, in cells from the middle at the top. Made by tools/draw_map.py: change it there.

const TALL := {
	"full": Vector2(320, 300), "safe": Vector2(200, 248), "top": 54.0, "ship": Vector2(110, 235),
	"places": {
		"caves": Vector2(-66, 90),
		"tower": Vector2(-6, 92),
		"wood": Vector2(66, 90),
		"lodge": Vector2(-66, 143),
		"granary": Vector2(-6, 143),
		"guildhall": Vector2(66, 143),
		"stall_berry": Vector2(-77, 192),
		"stall_timber": Vector2(-33, 192),
		"stall_crystal": Vector2(11, 192),
		"cabin": Vector2(73, 192),
		"meadow": Vector2(-60, 236),
		"harbour": Vector2(70, 240),
	},
	"nodes": [Vector2(-66, 101), Vector2(-30, 103), Vector2(-4, 104), Vector2(58, 103), Vector2(-66, 154), Vector2(-31, 153), Vector2(-4, 155), Vector2(14, 154), Vector2(54, 155), Vector2(70, 156), Vector2(-70, 203), Vector2(-34, 204), Vector2(4, 204), Vector2(28, 200), Vector2(54, 204), Vector2(76, 205), Vector2(-8, 220), Vector2(28, 176)],
	"links": [Vector2i(0, 1), Vector2i(1, 2), Vector2i(2, 3), Vector2i(1, 5), Vector2i(4, 5), Vector2i(5, 6), Vector2i(6, 7), Vector2i(7, 8), Vector2i(8, 9), Vector2i(7, 17), Vector2i(17, 13), Vector2i(10, 11), Vector2i(11, 12), Vector2i(12, 13), Vector2i(13, 14), Vector2i(14, 15), Vector2i(12, 16)],
	"lamps": [Vector2(-34, 146), Vector2(18, 146), Vector2(-98, 197), Vector2(34, 188), Vector2(98, 198), Vector2(-20, 226), Vector2(-36, 94), Vector2(94, 150)],
	"sparks": [Vector2(18, 270), Vector2(19, 270), Vector2(19, 288), Vector2(21, 276), Vector2(22, 294), Vector2(23, 261), Vector2(28, 144), Vector2(28, 261), Vector2(29, 159), Vector2(29, 261), Vector2(29, 288), Vector2(30, 144), Vector2(30, 159), Vector2(30, 270), Vector2(31, 66), Vector2(33, 204), Vector2(34, 216), Vector2(36, 183), Vector2(36, 204), Vector2(37, 183), Vector2(37, 198), Vector2(40, 171), Vector2(40, 183), Vector2(41, 246), Vector2(42, 222), Vector2(44, 180), Vector2(47, 222), Vector2(47, 264), Vector2(48, 222), Vector2(48, 264), Vector2(49, 222), Vector2(49, 243), Vector2(50, 258), Vector2(51, 258), Vector2(61, 246), Vector2(63, 264), Vector2(65, 240), Vector2(65, 270), Vector2(66, 270), Vector2(66, 288), Vector2(67, 240), Vector2(67, 288), Vector2(70, 282), Vector2(71, 246), Vector2(71, 282), Vector2(72, 246), Vector2(72, 294), Vector2(74, 297), Vector2(76, 252), Vector2(77, 258), Vector2(77, 285), Vector2(79, 258), Vector2(79, 285), Vector2(80, 258), Vector2(84, 255), Vector2(85, 255), Vector2(87, 228), Vector2(88, 252), Vector2(89, 252), Vector2(89, 255), Vector2(90, 279), Vector2(90, 294), Vector2(91, 252), Vector2(92, 294), Vector2(94, 288), Vector2(97, 270), Vector2(98, 270), Vector2(99, 264), Vector2(100, 270), Vector2(109, 225), Vector2(112, 222), Vector2(113, 243), Vector2(113, 285), Vector2(114, 237), Vector2(114, 243), Vector2(115, 243), Vector2(115, 270), Vector2(120, 264), Vector2(120, 285), Vector2(120, 291), Vector2(121, 285), Vector2(123, 264), Vector2(126, 264), Vector2(137, 246), Vector2(138, 246), Vector2(138, 279), Vector2(139, 231), Vector2(139, 246), Vector2(141, 228), Vector2(143, 246), Vector2(143, 258), Vector2(145, 246), Vector2(146, 270), Vector2(147, 270), Vector2(148, 258), Vector2(149, 291), Vector2(150, 258), Vector2(150, 270), Vector2(151, 258), Vector2(151, 291), Vector2(152, 252), Vector2(152, 270), Vector2(155, 225), Vector2(155, 267), Vector2(156, 225), Vector2(156, 240), Vector2(158, 225)],
}

const WIDE := {
	"full": Vector2(640, 270), "safe": Vector2(412, 214), "top": 50.0, "ship": Vector2(222, 204),
	"places": {
		"caves": Vector2(-166, 96),
		"lodge": Vector2(-96, 101),
		"granary": Vector2(-38, 100),
		"tower": Vector2(12, 98),
		"guildhall": Vector2(72, 101),
		"wood": Vector2(164, 98),
		"meadow": Vector2(-150, 192),
		"stall_berry": Vector2(-76, 164),
		"stall_timber": Vector2(-28, 164),
		"stall_crystal": Vector2(20, 164),
		"cabin": Vector2(78, 166),
		"harbour": Vector2(160, 198),
	},
	"nodes": [Vector2(-166, 108), Vector2(-126, 112), Vector2(-94, 113), Vector2(-38, 113), Vector2(12, 112), Vector2(50, 113), Vector2(74, 114), Vector2(100, 114), Vector2(134, 115), Vector2(166, 112), Vector2(-122, 150), Vector2(-120, 178), Vector2(-76, 177), Vector2(-28, 178), Vector2(20, 178), Vector2(50, 178), Vector2(78, 179), Vector2(50, 146), Vector2(-52, 194), Vector2(0, 196)],
	"links": [Vector2i(0, 1), Vector2i(1, 2), Vector2i(2, 3), Vector2i(3, 4), Vector2i(4, 5), Vector2i(5, 6), Vector2i(6, 7), Vector2i(7, 8), Vector2i(8, 9), Vector2i(1, 10), Vector2i(10, 11), Vector2i(11, 12), Vector2i(12, 13), Vector2i(13, 14), Vector2i(14, 15), Vector2i(15, 16), Vector2i(5, 17), Vector2i(17, 15), Vector2i(12, 18), Vector2i(14, 19), Vector2i(18, 19)],
	"lamps": [Vector2(-130, 104), Vector2(-64, 104), Vector2(40, 104), Vector2(102, 106), Vector2(-104, 168), Vector2(46, 168), Vector2(106, 170), Vector2(-52, 168), Vector2(-4, 168), Vector2(-190, 160)],
	"sparks": [Vector2(107, 138), Vector2(108, 138), Vector2(109, 222), Vector2(112, 180), Vector2(112, 243), Vector2(114, 156), Vector2(114, 168), Vector2(115, 180), Vector2(119, 264), Vector2(126, 234), Vector2(131, 240), Vector2(134, 204), Vector2(139, 228), Vector2(139, 258), Vector2(142, 258), Vector2(144, 246), Vector2(146, 204), Vector2(148, 204), Vector2(150, 246), Vector2(154, 264), Vector2(156, 264), Vector2(157, 264), Vector2(161, 243), Vector2(163, 237), Vector2(167, 204), Vector2(180, 249), Vector2(185, 222), Vector2(191, 207), Vector2(197, 246), Vector2(198, 264), Vector2(203, 249), Vector2(207, 198), Vector2(211, 198), Vector2(214, 240), Vector2(215, 228), Vector2(216, 240), Vector2(217, 258), Vector2(219, 228), Vector2(224, 210), Vector2(228, 240), Vector2(234, 252), Vector2(238, 234), Vector2(242, 204), Vector2(243, 246), Vector2(245, 186), Vector2(246, 264), Vector2(252, 210), Vector2(257, 189), Vector2(260, 228), Vector2(268, 240), Vector2(271, 264), Vector2(276, 222), Vector2(281, 219), Vector2(286, 186), Vector2(288, 186), Vector2(288, 258), Vector2(291, 186), Vector2(298, 201), Vector2(299, 237), Vector2(300, 201), Vector2(300, 252), Vector2(301, 237), Vector2(311, 216), Vector2(313, 213), Vector2(315, 246), Vector2(317, 246)],
}
