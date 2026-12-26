package share

import (
	"os"
	"path/filepath"
	"testing"
)

func TestCloudShareInputs(t *testing.T) {
	for _, tc := range []struct{ text, provider, id, code string }{
		{"https://drive.uc.cn/s/0abcd12345eff?entry=webother&public=1", "uc", "0abcd12345eff", ""},
		{"drive.uc.cn/s/abc0123456789密码：zY8m", "uc", "abc0123456789", "zY8m"},
		{"提取码：qPz9 https://drive.uc.cn/s/abc0123456789", "uc", "abc0123456789", "qPz9"},
		{"https://pan.xunlei.com/s/VP_A-bC123?pwd=abcd", "xunlei", "VP_A-bC123", "abcd"},
		{"pan.xunlei.com/s/VP_A-bC123 提取码 b45Z", "xunlei", "VP_A-bC123", "b45Z"},
	} {
		got := Detect(tc.text)
		if len(got.Shares) != 1 || len(got.Direct)+len(got.Unknown) != 0 {
			t.Errorf("%s: %+v", tc.text, got)
			continue
		}
		l := got.Shares[0]
		if l.ID != tc.id || l.Provider != tc.provider || l.Pwd != tc.code || l.ProviderName == tc.provider {
			t.Errorf("%s: %+v", tc.text, l)
		}
	}
	mixed := Detect("https://drive.uc.cn/s/abc0123456789?public=1\nhttps://drive.uc.cn/s/abc0123456789?entry=webother\nhttps://pan.xunlei.com/s/VP_A-bC123?pwd=Xd12")
	if len(mixed.Shares) != 2 || mixed.Shares[0].Pwd != "" || mixed.Shares[1].Pwd != "Xd12" {
		t.Errorf("不同入口与提取码混淆：%+v", mixed)
	}
	for _, bad := range []string{"https://pan.xunlei.com/", "https://drive.uc.cn.evil.test/s/abc0123456789",
		"https://drive.uc.cn/s/", "https://pan.xunlei.com/s/help", "https://notdrive.uc.cn/s/abc0123456789"} {
		if len(Detect(bad).Shares) != 0 {
			t.Errorf("不应该识别为网盘分享 %q", bad)
		}
	}
}

func TestDetectShareTexts(t *testing.T) {
	cases := []struct {
		name     string
		text     string
		provider string
		id       string
		pwd      string
		extra    map[string]string
	}{
		{"百度整段文案", "通过网盘分享的文件：示例图片.jpg\n链接: https://pan.baidu.com/s/1xYzAbCdEf12-ghIjKlMnOp?pwd=a1b2 提取码: a1b2 \n--来自百度网盘超级会员的分享",
			Baidu, "1xYzAbCdEf12-ghIjKlMnOp", "a1b2", nil},
		{"百度链接后紧跟中文", "链接:https://pan.baidu.com/s/1QwErTyUiOpAsDfGhJkLzX?pwd=7788 \n复制这段内容打开「百度网盘APP 即可获取」",
			Baidu, "1QwErTyUiOpAsDfGhJkLzX", "7788", nil},
		{"百度提取码只在文字里", "链接：https://pan.baidu.com/s/1AbCdEf 提取码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"百度二维码里的 /p/s/ 链接（提取码为空）", "https://pan.baidu.com/p/s/1QwErTyUiOpAsDfGhJkLzX_g?pwd=", Baidu, "1QwErTyUiOpAsDfGhJkLzX_g", "", nil},
		{"百度链接和提取码粘在一起", "https://pan.baidu.com/s/1AbCdEf提取码:abcd", Baidu, "1AbCdEf", "abcd", nil},
		{"百度旧式链接", "https://pan.baidu.com/share/init?surl=AbCdEf", Baidu, "1AbCdEf", "", nil},
		{"省略 https", "pan.baidu.com/s/1AbCdEf 密码 1234", Baidu, "1AbCdEf", "1234", nil},
		{"百度编号不是 1 开头", "通过网盘分享的文件：示例\n链接: https://pan.baidu.com/s/5Example?pwd=a1b2 提取码: a1b2", Baidu, "5Example", "a1b2", nil},
		{"百度编号不是 1 开头的 /p/s/ 链接", "https://pan.baidu.com/p/s/5Example?pwd=", Baidu, "5Example", "", nil},
		{"百度编号不是 1 开头，粘着提取码", "https://pan.baidu.com/s/5Example提取码:abcd", Baidu, "5Example", "abcd", nil},
		{"百度编号不是 1 开头，粘着别的中文", "yun.baidu.com/s/5Example复制打开，提取码：x9y8", Baidu, "5Example", "x9y8", nil},
		{"百度编号不是 1 开头，# 后面是文件夹", "https://pan.baidu.com/s/5Example#list/path=%2F", Baidu, "5Example", "", nil},
		{"百度编号是字母、下划线开头", "https://pan.baidu.com/s/_Ex-ample", Baidu, "_Ex-ample", "", nil},
		{"百度旧式链接照旧补 1", "https://pan.baidu.com/share/init?surl=5Example", Baidu, "15Example", "", nil},
		{"夸克文案（口令不是链接）", "我用夸克网盘给你分享了「示例文件合集」，点击链接或复制整段内容，打开「夸克APP」即可获取。\n/~00aa11bb22~:/\n链接：https://pan.quark.cn/s/0a1b2c3d4e5f",
			Quark, "0a1b2c3d4e5f", "", nil},
		{"夸克文案带提取码（口令不是提取码）", "我用夸克网盘给你分享了「示例歌曲 (现场版...示例歌手」，点击链接或复制整段内容，打开「夸克APP」即可获取。\n/~9zyx8wvUTs~:/\n链接：https://pan.quark.cn/s/0a1b2c3d4e5f\n提取码：7abc",
			Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"夸克提取码在网址的 # 后面", "https://pan.quark.cn/s/0a1b2c3d4e5f#/list/share?pwd=7abc", Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"夸克网址的 # 后面没有提取码", "https://pan.quark.cn/s/0a1b2c3d4e5f#/list/share 复制打开", Quark, "0a1b2c3d4e5f", "", nil},
		{"提取码用方括号括起来", "夸克：https://pan.quark.cn/s/0a1b2c3d4e5f 提取码【7abc】", Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"提取码用圆括号括起来、写在链接前面", "提取码（7abc）链接 https://pan.quark.cn/s/0a1b2c3d4e5f", Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"提取码是……", "https://pan.baidu.com/s/1AbCdEf 提取码是 x9y8，别忘了", Baidu, "1AbCdEf", "x9y8", nil},
		{"提取码为：……", "https://pan.baidu.com/s/1AbCdEf 密码为：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"没有提取码", "https://pan.quark.cn/s/0a1b2c3d4e5f 提取码：无", Quark, "0a1b2c3d4e5f", "", nil},
		{"解压密码写在提取码前面", "https://pan.quark.cn/s/0a1b2c3d4e5f 解压密码【acgn1234】 提取码：7abc", Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"解压密码是……", "https://pan.quark.cn/s/0a1b2c3d4e5f 解压密码是acgn 提取码：7abc", Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"别的叫法的压缩包密码", "压缩文件密码：acgn1234 https://pan.baidu.com/s/1AbCdEf 密码：acgn1234 提取码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"压缩包的密码在提取码后面", "https://pan.baidu.com/s/1AbCdEf 密码：x9y8 压缩包的密码：acgn1234", Baidu, "1AbCdEf", "x9y8", nil},
		{"只有解压密码", "https://pan.quark.cn/s/0a1b2c3d4e5f 解压密码：acgn1234", Quark, "0a1b2c3d4e5f", "", nil},
		{"解压密码在后面、提取码在链接前面", "提取码 7abc https://pan.quark.cn/s/0a1b2c3d4e5f 解压密码: acgn1234", Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"隔着空格的压缩包密码", "https://pan.quark.cn/s/0a1b2c3d4e5f 解压 密码：acgn1234", Quark, "0a1b2c3d4e5f", "", nil},
		{"zip 密码", "https://pan.quark.cn/s/0a1b2c3d4e5f zip 密码：acgn1234", Quark, "0a1b2c3d4e5f", "", nil},
		{"解压密码：无，提取码在下一行", "资源名称：示例游戏\n解压密码：无\n提取码：x9y8\n链接：https://pan.baidu.com/s/1AbCdEf", Baidu, "1AbCdEf", "x9y8", nil},
		{"解压密码：无，提取码在同一行", "https://pan.baidu.com/s/1AbCdEf 解压密码：无 提取码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"有效期：无，密码在下一行", "https://pan.baidu.com/s/1AbCdEf\n有效期：无\n密码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"压缩包的文件名在提取码前面", "示例软件 v3.2.zip\n提取码：x9y8\nhttps://pan.baidu.com/s/1AbCdEf", Baidu, "1AbCdEf", "x9y8", nil},
		{"压缩包的文件名在密码前面", "https://pan.baidu.com/s/1AbCdEf 示例资源.7z 密码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"格式：zip，提取码在下一行", "https://pan.baidu.com/s/1AbCdEf\n格式：zip\n提取码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"说的是解压，不是解压密码", "https://pan.baidu.com/s/1AbCdEf 解压即玩 提取码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"提醒不要在线解压，提取码在下一行", "https://pan.baidu.com/s/1AbCdEf\n不要在线解压\n提取码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"提取码和解压密码一样", "https://pan.baidu.com/s/1AbCdEf 提取码/解压密码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"提取码和解压密码一样（顿号）", "https://pan.baidu.com/s/1AbCdEf 提取码、解压密码：x9y8", Baidu, "1AbCdEf", "x9y8", nil},
		{"无密码", "https://pan.quark.cn/s/0a1b2c3d4e5f 无密码【2026】合集", Quark, "0a1b2c3d4e5f", "", nil},
		{"免密码", "https://pan.quark.cn/s/0a1b2c3d4e5f 免密码 (1080p)", Quark, "0a1b2c3d4e5f", "", nil},
		{"无需提取码", "https://pan.quark.cn/s/0a1b2c3d4e5f 无需提取码 2026 合集", Quark, "0a1b2c3d4e5f", "", nil},
		{"不需要提取码", "https://pan.quark.cn/s/0a1b2c3d4e5f 不需要提取码【1080p】", Quark, "0a1b2c3d4e5f", "", nil},
		{"「免费」不是「免」", "https://pan.quark.cn/s/0a1b2c3d4e5f 永久免费 提取码 7abc", Quark, "0a1b2c3d4e5f", "7abc", nil},
		{"123 新域名", "https://1000000001.share.123pan.cn/123pan/AbCdEf-g1H2?pwd=1234#", Pan123, "AbCdEf-g1H2", "1234", nil},
		{"123 旧域名带 html", "https://www.123pan.com/s/abc-DEF.html 提取码:wxyz", Pan123, "abc-DEF", "wxyz", nil},
		{"123 备用域名", "https://www.123865.com/s/Ab12-xY9", Pan123, "Ab12-xY9", "", nil},
		{"Mega 文件", "https://mega.nz/file/Zk3mQ9pL#Xq1_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-Ab（小文件）",
			Mega, "Zk3mQ9pL", "", map[string]string{"kind": "file", "key": "Xq1_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-Ab"}},
		{"Mega 文件夹子目录", "https://mega.nz/folder/AbCdEfGh#0123456789abcdefABCDEF/folder/ZyXwVuTs",
			Mega, "AbCdEfGh", "", map[string]string{"kind": "folder", "key": "0123456789abcdefABCDEF", "sub": "ZyXwVuTs"}},
		{"Mega 旧格式文件夹", "https://mega.nz/#F!AbCdEfGh!0123456789abcdefABCDEF",
			Mega, "AbCdEfGh", "", map[string]string{"kind": "folder", "key": "0123456789abcdefABCDEF"}},
		{"PikPak 整段文案（密码写在文字里）", "https://mypikpak.com/s/VPabcDEF123o2 密码: 1234 示例视频.mkv 复制这段内容后打开 PikPak-App，畅享极速秒播",
			PikPak, "VPabcDEF123o2", "1234", nil},
		{"PikPak 分享里的文件夹", "https://mypikpak.com/s/VPabcDEF123o2/VPdir456o1?act=play",
			PikPak, "VPabcDEF123o2", "", map[string]string{"sub": "VPdir456o1"}},
		{"PikPak 备用域名、省略 https", "mypikpak.net/s/VPabcDEF123o2", PikPak, "VPabcDEF123o2", "", nil},
		{"Mega 密钥单独给出", "https://mega.nz/file/Zk3mQ9pL 密钥：Xq1_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-Ab",
			Mega, "Zk3mQ9pL", "", map[string]string{"kind": "file", "key": "Xq1_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-Ab"}},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			r := Detect(c.text)
			if len(r.Shares) != 1 {
				t.Fatalf("应识别出 1 个分享，实际 %d：%+v", len(r.Shares), r)
			}
			l := r.Shares[0]
			if l.Provider != c.provider || l.ID != c.id || l.Pwd != c.pwd {
				t.Fatalf("识别结果不对：%+v", l)
			}
			if l.Provider == Baidu && l.URL != "https://pan.baidu.com/s/"+c.id {
				t.Fatalf("网址里的编号变了：%s", l.URL)
			}
			for k, v := range c.extra {
				if l.Extra[k] != v {
					t.Fatalf("Extra[%s]=%q，期望 %q", k, l.Extra[k], v)
				}
			}
			if len(r.Direct) != 0 {
				t.Fatalf("不应有直链：%v", r.Direct)
			}
		})
	}
}

func TestDetectMultipleLinksEachOwnCode(t *testing.T) {
	text := `链接1：https://pan.baidu.com/s/1Aaaa 提取码：1111
链接2：https://pan.baidu.com/s/1Bbbb
链接3：https://pan.quark.cn/s/abc123 提取码：3333
https://pan.baidu.com/s/1Aaaa?pwd=1111`
	r := Detect(text)
	if len(r.Shares) != 3 {
		t.Fatalf("应识别出 3 个（重复的合并），实际：%+v", r.Shares)
	}
	want := map[string]string{"1Aaaa": "1111", "1Bbbb": "", "abc123": "3333"}
	for _, l := range r.Shares {
		if l.Pwd != want[l.ID] {
			t.Fatalf("%s 的提取码是 %q，期望 %q", l.ID, l.Pwd, want[l.ID])
		}
	}
}

func TestDetectDirectAndUnknown(t *testing.T) {
	r := Detect("下载 https://example.com/文件.zip ，还有 https://pan.baidu.com/disk/main 和 http://a.b/c.iso。")
	if len(r.Shares) != 0 {
		t.Fatalf("不应有分享：%+v", r.Shares)
	}
	if len(r.Direct) != 2 || r.Direct[0] != "https://example.com/文件.zip" || r.Direct[1] != "http://a.b/c.iso" {
		t.Fatalf("直链识别不对：%q", r.Direct)
	}
	if len(r.Unknown) != 1 || r.Unknown[0] != "https://pan.baidu.com/disk/main" {
		t.Fatalf("网盘非分享链接应归为无法识别：%q", r.Unknown)
	}
}

// 百度网盘自己的网页，和 /s/ 后面不是编号的，都不算分享
func TestDetectBaiduNotShare(t *testing.T) {
	for _, u := range []string{
		"https://pan.baidu.com/", "https://pan.baidu.com/disk/main", "https://pan.baidu.com/disk/help", "https://pan.baidu.com/share/home?uk=1000001",
		"https://pan.baidu.com/s", "https://pan.baidu.com/s/", "https://pan.baidu.com/p/s/", "https://pan.baidu.com/s/?pwd=abcd", "https://pan.baidu.com/s/#list/path=%2F",
		"https://pan.baidu.com/s/示例文件夹", "https://pan.baidu.com/s/help", "https://pan.baidu.com/s/index.html", "https://pan.baidu.com/s/9/ExampleDoc",
	} {
		r := Detect(u)
		if len(r.Shares) != 0 || len(r.Direct) != 0 || len(r.Unknown) != 1 || r.Unknown[0] != u {
			t.Errorf("%s 不是分享：%+v", u, r)
		}
	}
}

func TestDetectTorrents(t *testing.T) {
	hex := "08ada5a7a6183aae1e09d831df6748d566095a10"
	r := Detect("磁力：magnet:?xt=urn:btih:08ADA5A7A6183AAE1E09D831DF6748D566095A10&dn=Sintel&tr=udp%3A%2F%2Fexplodie.org%3A6969，复制下载")
	if len(r.Shares) != 1 || r.Shares[0].Provider != Torrent || r.Shares[0].ID != hex || r.Shares[0].Extra["kind"] != "magnet" ||
		r.Shares[0].URL != "magnet:?xt=urn:btih:08ADA5A7A6183AAE1E09D831DF6748D566095A10&dn=Sintel&tr=udp%3A%2F%2Fexplodie.org%3A6969" {
		t.Fatalf("十六进制磁力链接：%+v", r)
	}
	// 同一个种子的 base32 写法：ID 一样，算重复
	r = Detect("magnet:?xt=urn:btih:BCW2LJ5GDA5K4HQJ3AY56Z2I2VTASWQQ\nmagnet:?xt=urn:btih:08ada5a7a6183aae1e09d831df6748d566095a10")
	if len(r.Shares) != 1 || r.Shares[0].ID != hex {
		t.Fatalf("base32 磁力链接：%+v", r)
	}
	r = Detect("种子 https://example.com/files/ubuntu-24.04.iso.torrent?x=1 下载")
	if len(r.Shares) != 1 || r.Shares[0].Provider != Torrent || r.Shares[0].Extra["kind"] != "url" || len(r.Direct) != 0 {
		t.Fatalf("种子网址：%+v", r)
	}
	r = Detect("magnet:?xt=urn:btih:08ada5a7a6183aae1e09d831df6748d566095a10&tr=http://tracker.example.com:80/announce" +
		"&xs=https://webtorrent.io/torrents/sintel.torrent")
	if len(r.Shares) != 1 || len(r.Direct) != 0 || r.Shares[0].Extra["kind"] != "magnet" {
		t.Fatalf("磁力链接里带的地址不该单独识别：%+v", r)
	}
	if r := Detect("magnet:?xt=urn:btih:1234"); len(r.Shares) != 0 {
		t.Fatalf("不完整的磁力链接不该识别：%+v", r)
	}
}

func TestDetectLocalTorrentFile(t *testing.T) {
	dir := t.TempDir()
	p := filepath.Join(dir, "我的 种子.torrent")
	if err := os.WriteFile(p, []byte("d4:infod4:name1:aee"), 0o644); err != nil {
		t.Fatal(err)
	}
	for _, text := range []string{p, "\"" + p + "\"", "file:///" + filepath.ToSlash(p)} {
		r := Detect("  " + text + "  \n")
		if len(r.Shares) != 1 || r.Shares[0].Extra["kind"] != "file" || filepath.Clean(r.Shares[0].URL) != p {
			t.Fatalf("%s：%+v", text, r)
		}
	}
	if r := Detect(filepath.Join(dir, "不存在.torrent")); len(r.Shares) != 0 {
		t.Fatalf("不存在的文件不该识别：%+v", r)
	}
}
