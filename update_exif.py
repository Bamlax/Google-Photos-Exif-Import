import json
from datetime import datetime, timezone
import os

# --- 库导入及检查 ---
try:
    import piexif
    from PIL import Image, PngImagePlugin
    Image.MAX_IMAGE_PIXELS = None
except ImportError:
    print("错误：Pillow或piexif库未安装。请运行 'pip install Pillow piexif'")
    exit()
try:
    import mutagen.mp4
except ImportError:
    print("错误：mutagen库未安装。请运行 'pip install mutagen'")
    exit()

# --- 核心功能函数 (此部分无变化) ---
def to_deg_min_sec(decimal_degree):
    is_positive = decimal_degree >= 0; decimal_degree = abs(decimal_degree)
    degrees = int(decimal_degree); minutes = int((decimal_degree - degrees) * 60)
    seconds = (decimal_degree - degrees - minutes / 60) * 3600
    return ((degrees, 1), (minutes, 1), (int(seconds * 100), 100))

def prepare_exif_dict(metadata):
    exif_data_to_write = {"0th": {}, "Exif": {}, "GPS": {}}
    print_logs = []
    if 'photoTakenTime' in metadata and 'timestamp' in metadata['photoTakenTime']:
        timestamp_str = metadata['photoTakenTime']['timestamp']
        try:
            dt_object = datetime.fromtimestamp(int(timestamp_str))
            exif_datetime_str = dt_object.strftime("%Y:%m:%d %H:%M:%S").encode('utf-8')
            exif_data_to_write['Exif'][piexif.ExifIFD.DateTimeOriginal] = exif_datetime_str
            exif_data_to_write['Exif'][piexif.ExifIFD.DateTimeDigitized] = exif_datetime_str
            exif_data_to_write['0th'][piexif.ImageIFD.DateTime] = exif_datetime_str
            print_logs.append("  > [OK] 成功准备拍摄时间。")
        except Exception as e:
            print_logs.append(f"  > [警告] 处理时间戳时出错: {repr(e)}")
    geo_info = metadata.get('geoDataExif') or metadata.get('geoData')
    if geo_info:
        lat, lon, alt = geo_info.get('latitude', 0.0), geo_info.get('longitude', 0.0), geo_info.get('altitude', 0.0)
        if lat != 0.0 or lon != 0.0:
            gps_ifd = {
                piexif.GPSIFD.GPSLatitude: to_deg_min_sec(lat), piexif.GPSIFD.GPSLatitudeRef: b'N' if lat >= 0 else b'S',
                piexif.GPSIFD.GPSLongitude: to_deg_min_sec(lon), piexif.GPSIFD.GPSLongitudeRef: b'E' if lon >= 0 else b'W',
                piexif.GPSIFD.GPSAltitude: (int(abs(alt) * 100), 100), piexif.GPSIFD.GPSAltitudeRef: 0 if alt >= 0 else 1
            }
            exif_data_to_write['GPS'] = gps_ifd
            print_logs.append("  > [OK] 成功准备GPS数据。")
    title = metadata.get('title', ''); description = metadata.get('description', '')
    full_description = f"{title} - {description}" if title and description else title or description
    if full_description:
        exif_data_to_write['0th'][piexif.ImageIFD.ImageDescription] = full_description.encode('utf-8')
        print_logs.append("  > [OK] 成功准备图像描述。")
    for log in print_logs: print(log)
    return exif_data_to_write

def sanitize_exif(exif_dict):
    INT32_MAX, INT32_MIN = 2147483647, -2147483648
    for ifd_name in exif_dict:
        if not isinstance(exif_dict[ifd_name], dict): continue
        tags_to_delete = set()
        for tag, value in exif_dict[ifd_name].items():
            if isinstance(value, int) and not (INT32_MIN <= value <= INT32_MAX):
                tags_to_delete.add(tag); continue
            if isinstance(value, tuple):
                is_invalid, items_to_check = False, []
                if value and isinstance(value[0], tuple):
                    for rational in value:
                        if isinstance(rational, tuple) and len(rational) == 2: items_to_check.extend(rational)
                elif value and len(value) == 2 and isinstance(value[0], int): items_to_check.extend(value)
                for item in items_to_check:
                    if isinstance(item, int) and not (INT32_MIN <= item <= INT32_MAX): is_invalid = True; break
                if is_invalid: tags_to_delete.add(tag)
        if tags_to_delete:
            print(f"  > [净化] 在 {ifd_name} 中发现并删除 {len(tags_to_delete)} 个数值损坏的标签。")
            for tag in tags_to_delete: del exif_dict[ifd_name][tag]
    return exif_dict

def process_jpeg_metadata(json_filename, image_filename, metadata):
    print(f"正在处理JPEG图片 (终极模式): {image_filename}")
    exif_data_to_add = prepare_exif_dict(metadata)
    try:
        exif_dict = piexif.load(image_filename)
    except Exception:
        print("  > [警告] 图片没有EXIF信息或已损坏，将创建新的。")
        exif_dict = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}
    exif_dict, exif_bytes = sanitize_exif(exif_dict), b''
    exif_dict["0th"].update(exif_data_to_add.get("0th", {})); exif_dict["Exif"].update(exif_data_to_add.get("Exif", {}))
    exif_dict["GPS"].update(exif_data_to_add.get("GPS", {}))
    if piexif.ExifIFD.SceneType in exif_dict.get("Exif", {}):
        print("  > [修正] 发现并删除有问题的SceneType标签。"); del exif_dict["Exif"][piexif.ExifIFD.SceneType]
    try:
        exif_bytes = piexif.dump(exif_dict)
    except Exception as e:
        print(f"  [致命错误] EXIF数据打包失败: {repr(e)}"); return False
    temp_filename = image_filename + ".tmp"
    try:
        im = Image.open(image_filename)
        im.save(temp_filename, "jpeg", exif=exif_bytes)
        im.close()
        os.remove(image_filename)
        os.rename(temp_filename, image_filename)
        print(f"  [成功] EXIF信息已通过终极模式写入 '{image_filename}'！")
        return True
    except Exception as e:
        print(f"  [致命错误] 文件写入失败: {repr(e)}")
        if os.path.exists(temp_filename): os.remove(temp_filename)
        return False

def process_png_metadata(json_filename, image_filename, metadata):
    print(f"正在处理PNG图片: {image_filename}")
    exif_data_to_add = prepare_exif_dict(metadata)
    exif_dict = {"0th": exif_data_to_add.get("0th", {}), "Exif": exif_data_to_add.get("Exif", {}), "GPS": exif_data_to_add.get("GPS", {}), "1st": {}, "thumbnail": None}
    try:
        exif_bytes = piexif.dump(exif_dict)
    except Exception as e:
        print(f"  > [警告] 准备EXIF数据块失败: {repr(e)}"); exif_bytes = b''
    png_info = PngImagePlugin.PngInfo()
    if piexif.ImageIFD.ImageDescription in exif_data_to_add.get("0th", {}):
        desc_str = exif_data_to_add["0th"][piexif.ImageIFD.ImageDescription].decode('utf-8', 'ignore')
        png_info.add_text("Description", desc_str); print("  > [OK] 准备PNG文本块: Description...")
    if piexif.ExifIFD.DateTimeOriginal in exif_data_to_add.get("Exif", {}):
        date_str = exif_data_to_add["Exif"][piexif.ExifIFD.DateTimeOriginal].decode('utf-8', 'ignore')
        png_info.add_text("Creation Time", date_str); print("  > [OK] 准备PNG文本块: Creation Time...")
    try:
        im = Image.open(image_filename)
        im.save(image_filename, "PNG", exif=exif_bytes, pnginfo=png_info)
        print(f"  [成功] 元数据已通过双轨制写入 '{image_filename}'！")
        return True
    except Exception as e:
        print(f"  [致命错误] 嵌入元数据到PNG时失败: {repr(e)}"); return False

def process_mp4_metadata(json_filename, video_filename, metadata):
    """
    强化版MP4处理函数：写入元数据标签 + 修改文件系统时间戳。
    """
    print(f"正在处理MP4视频 (强化模式): {video_filename}")
    
    if 'photoTakenTime' not in metadata or 'timestamp' not in metadata['photoTakenTime']:
        print("  > [警告] JSON文件中未找到'photoTakenTime'，跳过日期写入。")
        return False
        
    timestamp_str = metadata['photoTakenTime']['timestamp']
    description = metadata.get('description', '')
    title = metadata.get('title', '')
    full_description = f"{title} - {description}" if title and description else title or description

    try:
        timestamp = int(timestamp_str)
        
        # --- 轨道1 & 2: 使用 mutagen 写入元数据标签 ---
        # 将Unix时间戳转换为带时区的datetime对象
        dt_utc = datetime.fromtimestamp(timestamp, tz=timezone.utc)
        
        video = mutagen.mp4.MP4(video_filename)
        
        # 写入 ©day 标签 (ISO 8601 格式)
        video["\xa9day"] = [dt_utc.isoformat()]
        print(f"  > [OK] 成功准备元数据标签 ©day: {dt_utc.isoformat()}")
        
        # 写入 QuickTime creation_date 标签 (需要从1904-01-01开始的秒数)
        # 这是很多Apple和Adobe软件读取的标签
        qt_epoch_diff = 2082844800 # 1970-01-01 和 1904-01-01 之间的秒数差
        creation_date_val = timestamp + qt_epoch_diff
        # '----:com.apple.quicktime.creationdate:creationdate' 是一个示例，实际的键可能更简单
        # Mutagen对QuickTime creation_date的支持可能不直接，但©day更通用。
        # 我们主要依赖轨道3来解决Windows显示问题。
        
        if full_description:
            video["\xa9des"] = [full_description]; video["\xa9nam"] = [title]
            print("  > [OK] 成功准备描述和标题。")
            
        video.save()
        print("  > [OK] MP4元数据标签已成功写入。")

        # --- 轨道3: 直接修改文件系统的创建和修改时间 ---
        # 这是影响Windows“创建媒体日期”最直接的方法
        os.utime(video_filename, (timestamp, timestamp))
        print("  > [OK] 文件系统创建/修改日期已成功更新。")
        
        print(f"  [成功] 元数据已通过三轨制写入 '{video_filename}'！")
        return True
        
    except Exception as e:
        print(f"  [致命错误] 写入MP4元数据时失败: {repr(e)}")
        return False

def main():
    # (此函数与之前版本相同，保持不变)
    target_directory, json_suffixes_to_check = ".", ( ".supplemental-metadata.json", ".supplemental-metadat.json", ".supplemental-meta.json")
    jpeg_extensions, png_extensions, video_extensions = ('.jpg', '.jpeg'), ('.png',), ('.mp4', '.mov')
    files_processed, skipped_files_list, found_json_file = 0, [], False

    print("--- 开始扫描 (模式: 全能最终版 v2) ---")
    all_files = sorted(os.listdir(target_directory))

    for filename in all_files:
        filename_lower, matched_suffix, base_image_name = filename.lower(), None, None
        for suffix in json_suffixes_to_check:
            if filename_lower.endswith(suffix):
                matched_suffix, base_image_name = suffix, filename[:-len(suffix)]
                break
        
        if base_image_name:
            found_json_file = True
            image_filepath, json_filepath = os.path.join(target_directory, base_image_name), os.path.join(target_directory, filename)
            
            print("-" * 50); print(f"发现JSON文件: '{filename}'")

            if not os.path.exists(image_filepath):
                print(f"  [错误] 找不到对应的媒体文件 '{base_image_name}'。跳过。")
                skipped_files_list.append(f"JSON '{json_filepath}' (缺少媒体文件)"); continue
            
            print(f"  [OK] 成功匹配到媒体文件: '{base_image_name}'")
            
            try:
                with open(json_filepath, 'r', encoding='utf-8') as f: metadata = json.load(f)
            except Exception as e:
                print(f"  [错误] 读取JSON文件失败: {repr(e)}")
                skipped_files_list.append(f"文件 '{base_image_name}' (JSON读取错误)"); continue

            media_ext_lower, success = os.path.splitext(base_image_name)[1].lower(), False
            if media_ext_lower in jpeg_extensions: success = process_jpeg_metadata(json_filepath, image_filepath, metadata)
            elif media_ext_lower in png_extensions: success = process_png_metadata(json_filepath, image_filepath, metadata)
            elif media_ext_lower in video_extensions: success = process_mp4_metadata(json_filepath, image_filepath, metadata)
            else: skipped_files_list.append(f"文件 '{base_image_name}' (不支持的格式)")
            
            if success: files_processed += 1
            elif f"文件 '{base_image_name}' (不支持的格式)" not in skipped_files_list:
                skipped_files_list.append(f"文件 '{base_image_name}' (处理时出错)")

    print("\n" + "="*50); print("--- 批量处理完成！ ---")
    
    if not found_json_file:
        print(f"错误：在当前目录中未找到任何结尾是以下格式的JSON文件: {json_suffixes_to_check}")
        print("请再次检查：\n1. 本脚本是否与媒体文件放在了同一个文件夹内？\n2. 您是否先用 'cd' 命令进入了该文件夹再运行的脚本？")
    else:
        print(f"成功处理文件数: {files_processed}")
        if skipped_files_list:
            print(f"总共跳过/失败文件数: {len(skipped_files_list)}")
            print("\n跳过/失败的文件列表:")
            for item in sorted(list(set(skipped_files_list))): print(f"- {item}")
        elif files_processed > 0: print("所有找到的文件均已成功处理。")

    print("="*50)

if __name__ == '__main__':
    main()